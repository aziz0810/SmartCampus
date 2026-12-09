"""SA-41: official-document API for responsables.

Routes live under ``/api/v1/admin/documents``: the candidates' own files use
``/documents`` in the API design (doc 3). Files go to SeaweedFS (SA-42),
their information to PostgreSQL (SA-14).
"""

from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.auth.dependencies import ResponsibleUser
from app.db import get_db
from app.models.documents import Document
from app.schemas.catalog import Page
from app.schemas.documents import (
    DocumentCategory,
    DocumentDetail,
    DocumentOut,
    DocumentStatus,
    DocumentUpdate,
    DownloadLink,
    EventOut,
    SyncJobOut,
    UploadOut,
    VersionOut,
)
from app.services import documents
from app.services.document_files import DocumentFileError
from app.services.documents import (
    DOWNLOAD_LINK_SECONDS,
    DocumentConflict,
    DocumentForbidden,
    DocumentInvalid,
    DocumentNotFound,
    NewDocument,
    SyncJobNotFound,
)
from app.storage import FileStorage, StorageUnavailable, get_storage

router = APIRouter(prefix="/api/v1/admin/documents", tags=["documents officiels"])

DbSession = Annotated[Session, Depends(get_db)]


def get_file_storage() -> FileStorage:
    """The file storage; replaced by an in-memory one in tests."""
    try:
        return get_storage()
    except StorageUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Stockage des fichiers indisponible.") from exc


Storage = Annotated[FileStorage, Depends(get_file_storage)]
_ERRORS = (
    SyncJobNotFound,
    DocumentNotFound,
    DocumentForbidden,
    DocumentConflict,
    DocumentInvalid,
    DocumentFileError,
    StorageUnavailable,
    LookupError,
)


def _raise(error: Exception) -> NoReturn:
    if isinstance(error, SyncJobNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Traitement introuvable.") from error
    if isinstance(error, (DocumentNotFound, LookupError)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document introuvable.") from error
    if isinstance(error, DocumentForbidden):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Permission insuffisante pour cette opération.") from error
    if isinstance(error, DocumentConflict):
        raise HTTPException(status.HTTP_409_CONFLICT, error.message) from error
    if isinstance(error, DocumentInvalid):
        raise HTTPException(422, error.message) from error
    if isinstance(error, DocumentFileError):
        raise HTTPException(error.status_code, error.message) from error
    if isinstance(error, StorageUnavailable):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Stockage des fichiers indisponible.") from error
    raise error


def _out(db: Session, document: Document) -> DocumentOut:
    out = DocumentOut.model_validate(document)
    current = documents.current_version(db, document.id)
    out.current_version = VersionOut.model_validate(current) if current else None
    return out


def _detail(db: Session, document: Document) -> DocumentDetail:
    return DocumentDetail(
        **_out(db, document).model_dump(),
        versions=[VersionOut.model_validate(v) for v in documents.versions(db, document.id)],
        events=[EventOut.model_validate(e) for e in documents.events(db, document.id)],
        sync_jobs=[SyncJobOut.model_validate(j) for j in documents.sync_jobs(db, document.id)],
    )


@router.post("", response_model=DocumentDetail, status_code=status.HTTP_201_CREATED)
def create_document(
    user: ResponsibleUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File(description="PDF ou DOCX")],
    title: Annotated[str, Form(min_length=1, max_length=255)],
    category: Annotated[DocumentCategory, Form()],
    institution_id: Annotated[int, Form()],
    formation_id: Annotated[int | None, Form()] = None,
    language: Annotated[str, Form(min_length=2, max_length=10)] = "fr",
):
    """Ajouter un document (brouillon) avec son premier fichier."""
    title = title.strip()
    if not title:
        raise HTTPException(422, "Le titre ne peut pas être vide.")
    data = NewDocument(
        institution_id=institution_id,
        title=title,
        category=category,
        formation_id=formation_id,
        language=language.strip(),
    )
    try:
        document = documents.create(db, user, data, file.file, file.filename, storage)
    except _ERRORS as exc:
        _raise(exc)
    return _detail(db, document)


@router.get("", response_model=Page[DocumentOut])
def list_documents(
    user: ResponsibleUser,
    db: DbSession,
    institution_id: int | None = None,
    formation_id: int | None = None,
    category: DocumentCategory | None = None,
    status_: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Lister les documents des établissements du responsable."""
    items, total = documents.list_documents(
        db, user, institution_id=institution_id, formation_id=formation_id,
        category=category, status=status_, page=page, size=size,
    )
    return Page(items=[_out(db, d) for d in items], total=total, page=page, size=size)


@router.get("/{document_id}", response_model=DocumentDetail)
def get_document(document_id: int, user: ResponsibleUser, db: DbSession):
    """Consulter un document : informations, versions et historique."""
    try:
        return _detail(db, documents.get(db, user, document_id))
    except _ERRORS as exc:
        _raise(exc)


@router.patch("/{document_id}", response_model=DocumentDetail)
def update_document(document_id: int, payload: DocumentUpdate, user: ResponsibleUser, db: DbSession):
    """Modifier le titre, la catégorie, la formation ou la langue."""
    try:
        return _detail(db, documents.update(db, user, document_id, payload))
    except _ERRORS as exc:
        _raise(exc)


@router.post("/{document_id}/versions", response_model=UploadOut, status_code=status.HTTP_201_CREATED)
def add_version(
    document_id: int,
    response: Response,
    user: ResponsibleUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File(description="PDF ou DOCX")],
):
    """Déposer une nouvelle version. Un fichier identique à la version courante
    renvoie 200 avec ``unchanged: true``."""
    try:
        result = documents.add_version(db, user, document_id, file.file, file.filename, storage)
    except _ERRORS as exc:
        _raise(exc)
    if result.unchanged:
        response.status_code = status.HTTP_200_OK
    return UploadOut(version=VersionOut.model_validate(result.version), unchanged=result.unchanged)


@router.post("/{document_id}/publish", response_model=DocumentDetail)
def publish_document(document_id: int, user: ResponsibleUser, db: DbSession):
    """Publier un brouillon (sa version courante)."""
    try:
        return _detail(db, documents.publish(db, user, document_id))
    except _ERRORS as exc:
        _raise(exc)


@router.post("/{document_id}/withdraw", response_model=DocumentDetail)
def withdraw_document(document_id: int, user: ResponsibleUser, db: DbSession):
    """Retirer un document. Rien n'est effacé ; le retrait est définitif."""
    try:
        return _detail(db, documents.withdraw(db, user, document_id))
    except _ERRORS as exc:
        _raise(exc)


@router.post("/{document_id}/sync-jobs/{job_id}/retry", response_model=DocumentDetail)
def retry_sync_job(document_id: int, job_id: int, user: ResponsibleUser, db: DbSession):
    """Relancer un traitement d'indexation en échec (SA-50)."""
    try:
        return _detail(db, documents.retry_sync_job(db, user, document_id, job_id))
    except _ERRORS as exc:
        _raise(exc)


@router.get("/{document_id}/versions/{version_id}/download", response_model=DownloadLink)
def download_version(document_id: int, version_id: int, user: ResponsibleUser, db: DbSession, storage: Storage):
    """Lien de téléchargement temporaire (5 min)."""
    try:
        url = documents.download_link(db, user, document_id, version_id, storage)
    except _ERRORS as exc:
        _raise(exc)
    return DownloadLink(url=url, expires_in_seconds=DOWNLOAD_LINK_SECONDS)
