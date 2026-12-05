"""Pydantic schemas for candidate profiles, permanent conversations, and session claiming."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import settings


class ClaimVisitorSessionRequest(BaseModel):
    visitor_session_id: UUID
    visitor_access_token: str = Field(min_length=1)
    consent: bool


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    channel: Literal["texte", "audio"] = "texte"
    language: str | None = Field(default=None, max_length=20)


class ConversationMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=settings.visitor_message_max_length)

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message cannot be blank.")
        return value


class ConversationMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: Literal["user", "assistant"]
    content: str
    detected_language: str | None = None
    intent: str | None = None
    sources: list[dict[str, Any]] | None = None
    created_at: datetime


class ConversationSummaryOut(BaseModel):
    id: int
    candidate_id: int
    visitor_session_id: UUID | None
    title: str | None
    channel: Literal["texte", "audio"]
    language: str | None
    message_count: int
    created_at: datetime
    updated_at: datetime


class ConversationDetailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    candidate_id: int
    visitor_session_id: UUID | None
    title: str | None
    channel: Literal["texte", "audio"]
    language: str | None
    created_at: datetime
    updated_at: datetime
    messages: list[ConversationMessageOut] = Field(default_factory=list)


class ClaimVisitorSessionResponse(BaseModel):
    conversation: ConversationDetailOut
    messages_imported: int
    already_claimed: bool = False


class CandidateProfileUpdate(BaseModel):
    academic_level: str | None = Field(default=None, max_length=255)
    qualification_id: int | None = Field(default=None, ge=1)
    favorite_subjects: list[str] | None = None
    interests: list[str] | None = None
    career_goal: str | None = None
    constraints: list[str] | None = None
    preferred_language: str | None = Field(default=None, max_length=20)


class CandidateProfileOut(BaseModel):
    user_id: int
    email: str
    full_name: str
    academic_level: str | None
    qualification_id: int | None
    favorite_subjects: list[str] | None
    interests: list[str] | None
    career_goal: str | None
    constraints: list[str] | None
    preferred_language: str | None
    created_at: datetime
    updated_at: datetime


class CandidateSummaryForStaff(BaseModel):
    user_id: int
    email: str
    full_name: str
    is_active: bool
    academic_level: str | None
    preferred_language: str | None
    conversation_count: int
    last_login_at: datetime | None
