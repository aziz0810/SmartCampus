"""SA-46 document passage indexing and removal services."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.documents import Document, DocumentPassage, DocumentSection, DocumentVersion
from app.rag.embeddings import EmbeddingProvider
from app.rag.pipeline import embed_document_version
from app.rag.types import EmbeddedChunk, ExtractedPage


def _version_document_statement(version_id: int, *, lock: bool = False):
    statement = (
        select(DocumentVersion, Document)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentVersion.id == version_id)
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return statement


def _require_indexable(version: DocumentVersion, document: Document, version_id: int) -> None:
    if document.status != "published":
        raise ValueError(f"Document version {version_id} does not belong to a published document.")
    if not version.is_current:
        raise ValueError(f"Document version {version_id} is not the current version.")
    if version.extraction_status not in {"ok", "partial"}:
        raise ValueError(f"Document version {version_id} has no usable extracted text.")


async def index_version(db: Session, version_id: int, provider: EmbeddingProvider) -> int:
    """Embed and atomically replace a document's passages with its current version.

    The caller owns the outer transaction and must commit or roll it back. The
    current-version and publication checks run both before embedding and again
    under row locks before existing passages are replaced.
    """
    record = db.execute(_version_document_statement(version_id)).one_or_none()
    if record is None:
        raise LookupError(f"Document version {version_id} not found.")
    version, document = record
    _require_indexable(version, document, version_id)
    original_extracted_at = version.extracted_at
    document_id = document.id

    sections = db.scalars(
        select(DocumentSection)
        .where(DocumentSection.version_id == version_id)
        .order_by(DocumentSection.position)
    ).all()
    pages = [
        ExtractedPage(
            text=section.text,
            page_number=section.page_number,
            section=section.heading,
        )
        for section in sections
    ]

    # Do all network work before touching persisted passages. A failed batch
    # therefore leaves the currently indexed document intact.
    embedded = await embed_document_version(version_id, pages, provider)

    current_record = db.execute(_version_document_statement(version_id, lock=True)).one_or_none()
    if current_record is None:
        raise LookupError(f"Document version {version_id} not found.")
    current_version, current_document = current_record
    _require_indexable(current_version, current_document, version_id)
    if current_version.extracted_at != original_extracted_at:
        raise ValueError(f"Document version {version_id} was re-extracted while indexing.")

    version_ids = select(DocumentVersion.id).where(DocumentVersion.document_id == document_id)
    with db.begin_nested():
        db.execute(
            delete(DocumentPassage)
            .where(DocumentPassage.version_id.in_(version_ids))
            .execution_options(synchronize_session=False)
        )
        db.add_all(_passage_rows(embedded))
        db.flush()
    return len(embedded)


def remove_document(db: Session, document_id: int) -> int:
    """Delete all passages for a document, across every document version.

    The caller owns the outer transaction and must commit or roll it back.
    """
    db.execute(select(Document.id).where(Document.id == document_id).with_for_update()).first()
    version_ids = select(DocumentVersion.id).where(DocumentVersion.document_id == document_id)
    with db.begin_nested():
        result = db.execute(
            delete(DocumentPassage)
            .where(DocumentPassage.version_id.in_(version_ids))
            .execution_options(synchronize_session=False)
        )
        db.flush()
    return max(result.rowcount or 0, 0)


def _passage_rows(embedded: Sequence[EmbeddedChunk]) -> list[DocumentPassage]:
    return [
        DocumentPassage(
            version_id=item.chunk.document_version_id,
            chunk_index=item.chunk.chunk_index,
            text=item.chunk.text,
            page_number=item.chunk.page_number,
            section=item.chunk.section,
            content_sha256=item.chunk.content_sha256,
            embedding=list(item.embedding),
            embedding_model=item.model,
        )
        for item in embedded
    ]
