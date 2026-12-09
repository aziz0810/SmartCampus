"""SA-41: manage official documents (add, read, edit, new version, publish, withdraw).

Access rules (API design, doc 3):
- writing (add, edit, new version, publish, withdraw) needs the ``administration``
  or ``direction`` permission on the document's institution (403 otherwise);
- reading needs any staff permission on that institution; a document of
  another institution answers 404, so nothing is revealed.

Life cycle: draft -> published -> withdrawn, or draft -> withdrawn.
Withdrawn is final: the document keeps its files and history but cannot be
edited, published again or receive files. Every change is logged in
``document_event`` and, when the search is affected, queued in
``document_sync_job`` (SA-48, see ``document_changes``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, BinaryIO

from sqlalchemy import Select, func, select
from sqlalchemy import update as sql_update  # update() below edits a document
from sqlalchemy.orm import Session

from app.auth.roles import effective_staff_permissions, is_responsible_role
from app.models.catalog import Formation, Institution
from app.models.documents import Document, DocumentEvent, DocumentSyncJob, DocumentVersion
from app.models.identity import AppUser
from app.schemas.documents import DocumentUpdate
from app.services.document_changes import record_change, send_after_commit
from app.services.document_files import StoredFile, store_document_file
from app.storage import FileStorage, StoredObjectNotFound

WRITE_PERMISSIONS = frozenset({"administration", "direction"})
READ_PERMISSIONS = frozenset({"academique", "entretien", "direction", "administration"})
DOWNLOAD_LINK_SECONDS = 300  # doc 3: "lien temporaire (5 min)"
EDITABLE_FIELDS = ("title", "category", "formation_id", "language")


class DocumentNotFound(Exception):
    pass


class DocumentForbidden(Exception):
    pass


class DocumentConflict(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class SyncJobNotFound(Exception):
    pass


class DocumentInvalid(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class NewDocument:
    institution_id: int
    title: str
    category: str
    formation_id: int | None = None
    language: str = "fr"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- permissions --------------------------------------------------------------


def _permissions(db: Session, user: AppUser, institution_id: int) -> set[str]:
    if not is_responsible_role(user.role.code):
        return set()
    return effective_staff_permissions(db, user, institution_id=institution_id)


def _check_write(db: Session, user: AppUser, institution_id: int) -> None:
    if not _permissions(db, user, institution_id) & WRITE_PERMISSIONS:
        raise DocumentForbidden()


def readable_institution_ids(db: Session, user: AppUser) -> list[int]:
    ids = db.scalars(select(Institution.id).order_by(Institution.id)).all()
    return [i for i in ids if _permissions(db, user, i) & READ_PERMISSIONS]


def _load(db: Session, user: AppUser, document_id: int, *, write: bool) -> Document:
    document = db.get(Document, document_id)
    if document is None:
        raise DocumentNotFound()
    permissions = _permissions(db, user, document.institution_id)
    if not permissions & READ_PERMISSIONS:
        raise DocumentNotFound()  # another institution: reveal nothing
    if write and not permissions & WRITE_PERMISSIONS:
        raise DocumentForbidden()
    return document


def _check_formation(db: Session, formation_id: int | None, institution_id: int) -> None:
    if formation_id is None:
        return
    formation = db.get(Formation, formation_id)
    if formation is None or formation.institution_id != institution_id:
        raise DocumentInvalid("La formation n'existe pas dans cet établissement.")


def _event(
    db: Session,
    document: Document,
    event_type: str,
    actor: AppUser,
    details: dict[str, Any] | None = None,
    version_id: int | None = None,
) -> None:
    # SA-48: the event, plus a sync job when the search is affected.
    record_change(
        db, document, event_type, actor_id=actor.id, details=details, version_id=version_id
    )


# --- reading ------------------------------------------------------------------


def current_version(db: Session, document_id: int) -> DocumentVersion | None:
    return db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.document_id == document_id, DocumentVersion.is_current
        )
    )


def versions(db: Session, document_id: int) -> list[DocumentVersion]:
    return list(
        db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_number)
        )
    )


def events(db: Session, document_id: int) -> list[DocumentEvent]:
    return list(
        db.scalars(
            select(DocumentEvent)
            .where(DocumentEvent.document_id == document_id)
            .order_by(DocumentEvent.occurred_at, DocumentEvent.id)
        )
    )


def sync_jobs(db: Session, document_id: int) -> list[DocumentSyncJob]:
    """SA-49: the document's indexing jobs, oldest first."""
    return list(
        db.scalars(
            select(DocumentSyncJob)
            .where(DocumentSyncJob.document_id == document_id)
            .order_by(DocumentSyncJob.id)
        )
    )


def retry_sync_job(db: Session, user: AppUser, document_id: int, job_id: int) -> Document:
    """SA-50: put a failed job back to ``pending`` and send it to the worker.

    Any failed job can be retried, even after the automatic retries ran out.
    The status only changes from ``failed``: two clicks send it once.
    """
    document = _load(db, user, document_id, write=True)
    retried = db.scalar(
        sql_update(DocumentSyncJob)
        .where(
            DocumentSyncJob.id == job_id,
            DocumentSyncJob.document_id == document_id,
            DocumentSyncJob.status == "failed",
        )
        .values(status="pending", next_retry_at=None)
        .returning(DocumentSyncJob.id)
        .execution_options(synchronize_session=False)
    )
    if retried is None:
        exists = db.scalar(
            select(DocumentSyncJob.id).where(
                DocumentSyncJob.id == job_id, DocumentSyncJob.document_id == document_id
            )
        )
        db.rollback()
        if exists is None:
            raise SyncJobNotFound()
        raise DocumentConflict("Seul un traitement en échec peut être relancé.")
    send_after_commit(db, job_id)
    db.commit()
    db.refresh(document)
    return document


def get(db: Session, user: AppUser, document_id: int) -> Document:
    return _load(db, user, document_id, write=False)


def list_documents(
    db: Session,
    user: AppUser,
    *,
    institution_id: int | None = None,
    formation_id: int | None = None,
    category: str | None = None,
    status: str | None = None,
    page: int = 1,
    size: int = 20,
) -> tuple[list[Document], int]:
    allowed = readable_institution_ids(db, user)
    if institution_id is not None:
        allowed = [i for i in allowed if i == institution_id]
    query: Select = select(Document).where(Document.institution_id.in_(allowed))
    if formation_id is not None:
        query = query.where(Document.formation_id == formation_id)
    if category is not None:
        query = query.where(Document.category == category)
    if status is not None:
        query = query.where(Document.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = db.scalars(
        query.order_by(Document.updated_at.desc(), Document.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    return list(items), total


def download_link(
    db: Session, user: AppUser, document_id: int, version_id: int, storage: FileStorage
) -> str:
    _load(db, user, document_id, write=False)
    version = db.get(DocumentVersion, version_id)
    if version is None or version.document_id != document_id:
        raise DocumentNotFound()
    try:
        return storage.temporary_url(version.storage_key, expires_seconds=DOWNLOAD_LINK_SECONDS)
    except StoredObjectNotFound as exc:
        raise DocumentNotFound() from exc


# --- writing ------------------------------------------------------------------


def create(
    db: Session,
    user: AppUser,
    data: NewDocument,
    upload: BinaryIO,
    filename: str | None,
    storage: FileStorage,
) -> Document:
    """Add a draft document with its first file (version 1), in one transaction."""
    _check_write(db, user, data.institution_id)
    _check_formation(db, data.formation_id, data.institution_id)
    document = Document(
        institution_id=data.institution_id,
        formation_id=data.formation_id,
        title=data.title,
        category=data.category,
        language=data.language,
        status="draft",
        created_by_id=user.id,
    )
    db.add(document)
    try:
        db.flush()
        _event(
            db,
            document,
            "created",
            user,
            {
                "title": data.title,
                "category": data.category,
                "institution_id": data.institution_id,
                "formation_id": data.formation_id,
            },
        )
        db.flush()
        # Commits the document, its event and version 1 together, or rolls
        # everything back (and removes the stored file) on failure.
        store_document_file(
            db, document.id, upload, filename, uploaded_by_id=user.id, storage=storage
        )
    except BaseException:
        db.rollback()
        raise
    db.refresh(document)
    return document


def update(db: Session, user: AppUser, document_id: int, payload: DocumentUpdate) -> Document:
    document = _load(db, user, document_id, write=True)
    if document.status == "withdrawn":
        raise DocumentConflict("Un document retiré ne peut plus être modifié.")
    requested = payload.model_dump(include=payload.model_fields_set & set(EDITABLE_FIELDS))
    for field in ("title", "category", "language"):
        if field in requested and requested[field] is None:
            raise DocumentInvalid(f"Le champ {field} ne peut pas être vide.")
    if "formation_id" in requested:
        _check_formation(db, requested["formation_id"], document.institution_id)

    changes = {
        field: {"from": getattr(document, field), "to": value}
        for field, value in requested.items()
        if getattr(document, field) != value
    }
    if not changes:
        return document
    for field, change in changes.items():
        setattr(document, field, change["to"])
    _event(db, document, "updated", user, {"changes": changes})
    db.commit()
    db.refresh(document)
    return document


def add_version(
    db: Session,
    user: AppUser,
    document_id: int,
    upload: BinaryIO,
    filename: str | None,
    storage: FileStorage,
) -> StoredFile:
    """Upload a new file; a withdrawn document refuses it (409, SA-42)."""
    _load(db, user, document_id, write=True)
    return store_document_file(
        db, document_id, upload, filename, uploaded_by_id=user.id, storage=storage
    )


def publish(db: Session, user: AppUser, document_id: int) -> Document:
    document = _load(db, user, document_id, write=True)
    if document.status != "draft":
        raise DocumentConflict(
            "Seul un brouillon peut être publié."
            if document.status == "published"
            else "Un document retiré ne peut plus être publié."
        )
    version = current_version(db, document_id)
    if version is None:
        raise DocumentConflict("Le document n'a pas de fichier à publier.")
    document.status = "published"
    document.published_at = _now()
    _event(db, document, "published", user, {"version_number": version.version_number}, version.id)
    db.commit()
    db.refresh(document)
    return document


def withdraw(db: Session, user: AppUser, document_id: int) -> Document:
    document = _load(db, user, document_id, write=True)
    if document.status == "withdrawn":
        raise DocumentConflict("Le document est déjà retiré.")
    previous = document.status
    document.status = "withdrawn"
    document.withdrawn_at = _now()
    _event(db, document, "withdrawn", user, {"previous_status": previous})
    db.commit()
    db.refresh(document)
    return document
