"""SA-41: data exchanged by the official-document API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.documents import DOCUMENT_CATEGORIES, DOCUMENT_STATUSES

DocumentCategory = Literal[DOCUMENT_CATEGORIES]  # type: ignore[valid-type]
DocumentStatus = Literal[DOCUMENT_STATUSES]  # type: ignore[valid-type]


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    version_number: int
    is_current: bool
    original_filename: str
    mime_type: str
    size_bytes: int
    checksum_sha256: str
    extraction_status: str
    uploaded_by_id: int | None
    created_at: datetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str
    version_id: int | None
    actor_id: int | None
    details: dict[str, Any] | None
    occurred_at: datetime


class SyncJobOut(BaseModel):
    """SA-49: indexing of the document for the chatbot search."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: int
    version_id: int | None
    action: str  # index | reindex | remove
    status: str  # pending | running | done | failed
    attempts: int
    passages_count: int | None
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    next_retry_at: datetime | None  # SA-50: automatic retry planned at


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    institution_id: int
    formation_id: int | None
    title: str
    category: str
    language: str
    status: str
    created_by_id: int | None
    published_at: datetime | None
    withdrawn_at: datetime | None
    created_at: datetime
    updated_at: datetime
    current_version: VersionOut | None = None


class DocumentDetail(DocumentOut):
    versions: list[VersionOut]
    events: list[EventOut]
    sync_jobs: list[SyncJobOut]


class DocumentUpdate(BaseModel):
    """Only the fields sent are changed; ``formation_id: null`` unlinks the formation."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    category: DocumentCategory | None = None
    formation_id: int | None = None
    language: str | None = Field(default=None, min_length=2, max_length=10)

    @field_validator("title", "language")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Ne peut pas être vide.")
        return value


class UploadOut(BaseModel):
    """Result of a new file: ``unchanged`` is true when it equals the current version."""

    version: VersionOut
    unchanged: bool


class DownloadLink(BaseModel):
    url: str
    expires_in_seconds: int
