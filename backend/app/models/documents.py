"""SA-14: official documents, their versions, change history and sync jobs.

Only documents imported by a responsable are stored here; candidates' own
files belong to the application tables (SA-13). Passages and embeddings are
owned by SA-45/46 and reference ``document_version.id``.

A document is never erased: removing it means ``status = 'withdrawn'``, which
keeps its files and history.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector

from app.models.base import Base, ProvenanceMixin, TimestampMixin

DOCUMENT_CATEGORIES = ("admission", "programme", "reglement", "frais", "calendrier", "autre")
DOCUMENT_STATUSES = ("draft", "published", "withdrawn")
DOCUMENT_MIME_TYPES = (
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
)
EXTRACTION_STATUSES = ("pending", "ok", "partial", "failed")
DOCUMENT_EVENT_TYPES = ("created", "updated", "version_added", "published", "withdrawn")
SYNC_ACTIONS = ("index", "reindex", "remove")
SYNC_STATUSES = ("pending", "running", "done", "failed")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Document(ProvenanceMixin, TimestampMixin, Base):
    """An official document (admission rules, programme, fees...)."""

    __tablename__ = "document"
    __table_args__ = (
        CheckConstraint(_in_list("category", DOCUMENT_CATEGORIES), name="category_allowed"),
        CheckConstraint(_in_list("status", DOCUMENT_STATUSES), name="status_allowed"),
        CheckConstraint(
            "status <> 'published' OR published_at IS NOT NULL", name="published_has_date"
        ),
        CheckConstraint(
            "status <> 'withdrawn' OR withdrawn_at IS NOT NULL", name="withdrawn_has_date"
        ),
        Index("ix_document_institution_status", "institution_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institution.id", ondelete="RESTRICT")
    )
    formation_id: Mapped[int | None] = mapped_column(
        ForeignKey("formation.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(20))
    language: Mapped[str] = mapped_column(String(10), server_default="fr")
    status: Mapped[str] = mapped_column(String(20), server_default="draft")
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="RESTRICT"), index=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentVersion(TimestampMixin, Base):
    """One uploaded file of a document. Exactly one version can be current."""

    __tablename__ = "document_version"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "version_number", name="uq_document_version_document_number"
        ),
        CheckConstraint("version_number > 0", name="version_number_positive"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint(_in_list("mime_type", DOCUMENT_MIME_TYPES), name="mime_type_allowed"),
        CheckConstraint(
            _in_list("extraction_status", EXTRACTION_STATUSES), name="extraction_status_allowed"
        ),
        CheckConstraint("char_length(checksum_sha256) = 64", name="checksum_length"),
        Index(
            "uq_document_version_one_current",
            "document_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("document.id", ondelete="RESTRICT"), index=True
    )
    version_number: Mapped[int] = mapped_column(SmallInteger)
    is_current: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    storage_key: Mapped[str] = mapped_column(String(500), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str] = mapped_column(String(64), index=True)
    uploaded_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="RESTRICT"), index=True
    )
    extraction_status: Mapped[str] = mapped_column(String(20), server_default="pending")
    extraction_note: Mapped[str | None] = mapped_column(Text)
    extracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentSection(Base):
    """SA-44: the text of one document version, in reading order.

    PDF: one section per page, or per bookmark title when the PDF has an
    outline (``page_number`` = page where the section starts). DOCX: one
    section per Word heading; DOCX has no fixed pages, so ``page_number`` is
    empty. Passages for search (SA-45/46) are cut from these sections.
    Re-running the extraction replaces all sections of the version.
    """

    __tablename__ = "document_section"
    __table_args__ = (
        UniqueConstraint("version_id", "position", name="uq_document_section_version_position"),
        CheckConstraint("position > 0", name="position_positive"),
        CheckConstraint("page_number IS NULL OR page_number > 0", name="page_number_positive"),
        CheckConstraint(
            "heading_level IS NULL OR (heading_level BETWEEN 1 AND 9)", name="heading_level_range"
        ),
        CheckConstraint(
            "(heading IS NULL) = (heading_level IS NULL)", name="heading_has_level"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("document_version.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    page_number: Mapped[int | None] = mapped_column(SmallInteger)
    heading: Mapped[str | None] = mapped_column(Text)
    heading_level: Mapped[int | None] = mapped_column(SmallInteger)
    text: Mapped[str] = mapped_column(Text)


class DocumentPassage(Base):
    """An embedded chunk from the current indexed version of a document."""

    __tablename__ = "document_passage"
    __table_args__ = (
        UniqueConstraint(
            "version_id", "chunk_index", name="uq_document_passage_version_chunk_index"
        ),
        CheckConstraint("chunk_index >= 0", name="chunk_index_nonnegative"),
        CheckConstraint("length(text) > 0", name="text_nonempty"),
        CheckConstraint("length(content_sha256) = 64", name="content_sha256_length"),
        Index(
            "ix_document_passage_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ).ddl_if(dialect="postgresql"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("document_version.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    page_number: Mapped[int | None] = mapped_column(SmallInteger)
    section: Mapped[str | None] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(
        Vector(1024).with_variant(JSON(), "sqlite"), nullable=False
    )
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DocumentEvent(Base):
    """Append-only history of what happened to a document (SA-48)."""

    __tablename__ = "document_event"
    __table_args__ = (
        CheckConstraint(_in_list("event_type", DOCUMENT_EVENT_TYPES), name="event_type_allowed"),
        Index("ix_document_event_document_occurred", "document_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id", ondelete="RESTRICT"))
    version_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_version.id", ondelete="RESTRICT"), index=True
    )
    event_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="RESTRICT"), index=True
    )
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DocumentSyncJob(TimestampMixin, Base):
    """Background update of the vector index after an event (SA-49/50).

    Created with its event by ``app.services.document_changes`` (SA-48), only
    when the change affects a published document.

    One job per event: a retry reuses the same row (``attempts`` + 1) instead
    of creating a new one, so retries cannot create duplicates.

    SA-50: a job that failed for a temporary reason (Ollama or storage down,
    worker stopped) gets ``next_retry_at``; Celery beat puts it back to
    ``pending`` at that time, until ``SYNC_MAX_ATTEMPTS`` is reached.
    """

    __tablename__ = "document_sync_job"
    __table_args__ = (
        CheckConstraint(_in_list("action", SYNC_ACTIONS), name="action_allowed"),
        CheckConstraint(_in_list("status", SYNC_STATUSES), name="status_allowed"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint(
            "action = 'remove' OR version_id IS NOT NULL", name="indexing_has_version"
        ),
        CheckConstraint(
            "status <> 'done' OR finished_at IS NOT NULL", name="done_has_finish_date"
        ),
        CheckConstraint(
            "next_retry_at IS NULL OR status = 'failed'", name="retry_only_when_failed"
        ),
        Index("ix_document_sync_job_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("document_event.id", ondelete="RESTRICT"), unique=True
    )
    document_id: Mapped[int] = mapped_column(
        ForeignKey("document.id", ondelete="RESTRICT"), index=True
    )
    version_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_version.id", ondelete="RESTRICT"), index=True
    )
    action: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    passages_count: Mapped[int | None]
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # SA-50: when beat retries a failed job by itself (None: no automatic retry).
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
