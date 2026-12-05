"""SA-42: store an official document's file and record it as a new version.

The file goes to the storage (SeaweedFS), its information to
``document_version`` (SA-14). Steps:

1. read the upload in chunks, refusing it past the size limit (413);
2. check the real type from the content, not the name: PDF or DOCX (415);
3. compute the SHA-256 checksum while reading;
4. same checksum as the current version: nothing new, return it as unchanged;
5. save the file under a key built by us: documents/<id>/v<n>/<sha256>.<ext>;
6. add the version, make it the only current one, log a ``version_added`` event
   (and a ``reindex`` sync job if the document is published, SA-48);
7. if the database step fails, delete the file again so no orphan is left.

The HTTP route (SA-41) maps the errors below to their status codes.
"""

from __future__ import annotations

import hashlib
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import BinaryIO

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.documents import Document, DocumentVersion
from app.services.document_changes import record_change
from app.storage import FileStorage, get_storage

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
EXTENSIONS = {PDF_MIME: "pdf", DOCX_MIME: "docx"}

CHUNK_SIZE = 1024 * 1024
SPOOL_IN_MEMORY_BYTES = 5 * 1024 * 1024
MAX_FILENAME_LENGTH = 255  # document_version.original_filename


class DocumentFileError(Exception):
    """A file cannot be stored; ``status_code`` is the HTTP code for SA-41."""

    status_code = 422

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class FileTooLarge(DocumentFileError):
    status_code = 413


class UnsupportedFileType(DocumentFileError):
    status_code = 415


class EmptyFile(DocumentFileError):
    status_code = 422


class DocumentNotWritable(DocumentFileError):
    status_code = 409


@dataclass(frozen=True)
class StoredFile:
    """Result of an upload: the current version and whether it is new."""

    version: DocumentVersion
    unchanged: bool


def max_upload_bytes() -> int:
    from app.config import settings

    return settings.document_max_upload_mb * 1024 * 1024


def clean_filename(name: str | None) -> str:
    """Keep only the last part of the user's file name, for display.

    It is never used to build the storage key.
    """
    base = PureWindowsPath(name or "").name.strip()  # handles both / and \
    base = "".join(ch for ch in base if ch.isprintable())
    if not base:
        return "document"
    return base[-MAX_FILENAME_LENGTH:]


def detect_mime_type(data: BinaryIO) -> str:
    """Return the MIME type from the file content; raise if not PDF/DOCX."""
    data.seek(0)
    head = data.read(8)
    data.seek(0)
    if head.startswith(b"%PDF-"):
        return PDF_MIME
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(data) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            names = set()
        finally:
            data.seek(0)
        if "word/document.xml" in names and "[Content_Types].xml" in names:
            return DOCX_MIME
    raise UnsupportedFileType("Only PDF and DOCX files are accepted.")


def _spool(upload: BinaryIO, max_bytes: int) -> tuple[BinaryIO, int, str]:
    """Copy the upload to a temporary file; return it, its size and SHA-256."""
    spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_IN_MEMORY_BYTES)
    digest = hashlib.sha256()
    size = 0
    try:
        while chunk := upload.read(CHUNK_SIZE):
            size += len(chunk)
            if size > max_bytes:
                raise FileTooLarge(f"The file is larger than {max_bytes // (1024 * 1024)} MB.")
            digest.update(chunk)
            spool.write(chunk)
    except BaseException:
        spool.close()
        raise
    if size == 0:
        spool.close()
        raise EmptyFile("The file is empty.")
    spool.seek(0)
    return spool, size, digest.hexdigest()


def storage_key(document_id: int, version_number: int, checksum: str, mime_type: str) -> str:
    return f"documents/{document_id}/v{version_number}/{checksum}.{EXTENSIONS[mime_type]}"


def store_document_file(
    db: Session,
    document_id: int,
    upload: BinaryIO,
    original_filename: str | None,
    *,
    uploaded_by_id: int | None = None,
    storage: FileStorage | None = None,
    max_bytes: int | None = None,
) -> StoredFile:
    """Store ``upload`` as the new current version of a document and commit.

    Raises ``LookupError`` if the document does not exist, a
    ``DocumentFileError`` for a refused file, and ``StorageUnavailable`` if
    SeaweedFS cannot be reached (nothing is written to the database then).
    """
    storage = storage if storage is not None else get_storage()
    limit = max_bytes if max_bytes is not None else max_upload_bytes()

    spool, size, checksum = _spool(upload, limit)
    try:
        mime_type = detect_mime_type(spool)

        # Lock the document row: two uploads at the same time get
        # consecutive version numbers instead of a unique-constraint error.
        document = db.execute(
            select(Document).where(Document.id == document_id).with_for_update()
        ).scalar_one_or_none()
        if document is None:
            raise LookupError(f"Document {document_id} not found.")
        if document.status == "withdrawn":
            raise DocumentNotWritable("A withdrawn document cannot receive new files.")

        current = db.execute(
            select(DocumentVersion).where(
                DocumentVersion.document_id == document_id, DocumentVersion.is_current
            )
        ).scalar_one_or_none()
        if current is not None and current.checksum_sha256 == checksum:
            db.rollback()  # release the lock, nothing changed
            return StoredFile(version=current, unchanged=True)

        last_number = db.execute(
            select(func.max(DocumentVersion.version_number)).where(
                DocumentVersion.document_id == document_id
            )
        ).scalar()
        version_number = (last_number or 0) + 1
        key = storage_key(document_id, version_number, checksum, mime_type)

        storage.save(key, spool, size=size, content_type=mime_type)
    except BaseException:
        db.rollback()
        spool.close()
        raise
    spool.close()

    try:
        # The old current version must be switched off before the new one is
        # inserted (partial unique index uq_document_version_one_current).
        db.execute(
            update(DocumentVersion)
            .where(DocumentVersion.document_id == document_id, DocumentVersion.is_current)
            .values(is_current=False)
        )
        version = DocumentVersion(
            document_id=document_id,
            version_number=version_number,
            is_current=True,
            storage_key=key,
            original_filename=clean_filename(original_filename),
            mime_type=mime_type,
            size_bytes=size,
            checksum_sha256=checksum,
            uploaded_by_id=uploaded_by_id,
        )
        db.add(version)
        db.flush()
        record_change(
            db,
            document,
            "version_added",
            actor_id=uploaded_by_id,
            version_id=version.id,
            details={
                "version_number": version_number,
                "checksum_sha256": checksum,
                "size_bytes": size,
                "mime_type": mime_type,
                "previous_version_id": current.id if current is not None else None,
            },
        )
        db.commit()
    except BaseException:
        db.rollback()
        try:
            storage.delete(key)
        except Exception:  # keep the original error; an orphan file is harmless
            pass
        raise

    db.refresh(version)
    return StoredFile(version=version, unchanged=False)
