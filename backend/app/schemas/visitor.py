from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import settings


class VisitorSessionCreated(BaseModel):
    session_id: UUID
    access_token: str
    expires_at: datetime
    message_limit: int
    memory_limit: int
    messages_remaining: int


class VisitorMessageCreate(BaseModel):
    content: str = Field(
        min_length=1,
        max_length=settings.visitor_message_max_length,
    )

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message cannot be blank.")
        return value


class VisitorMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: Literal["user", "assistant"]
    content: str
    sources: list[dict[str, Any]] | None = None
    created_at: datetime


class VisitorMessageAdded(BaseModel):
    message: VisitorMessageResponse
    messages_remaining: int


# --- SA-37: chat bound to the visitor session memory ----------------------

# Same bound as the generic /api/v1/chat endpoint (LLM input budget).
VISITOR_CHAT_MAX_LENGTH = 2000


class VisitorChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=VISITOR_CHAT_MAX_LENGTH)
    language_hint: Literal["fr", "ar-tn", "arabizi"] | None = None

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message cannot be blank.")
        return value


class VisitorChatResponse(BaseModel):
    user_message: VisitorMessageResponse
    assistant_message: VisitorMessageResponse
    messages_remaining: int
    model: str
    request_id: str
    # No RAG yet: replies are not grounded in official documents.
    grounded: Literal[False] = False
