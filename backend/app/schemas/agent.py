"""Pydantic schemas for agentic chat, tool traces, and explicit HITL confirmations."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.llm.schemas import ChatTurn, UsageResponse


class AgentChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)
    language_hint: Literal["fr", "ar-tn", "arabizi"] | None = None

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message cannot be blank.")
        return value


class AgentSessionChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    language_hint: Literal["fr", "ar-tn", "arabizi"] | None = None

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message cannot be blank.")
        return value


class ToolCallRecordOut(BaseModel):
    tool_name: str
    status: str
    reason: str | None = None


class PendingConfirmationOut(BaseModel):
    action_id: UUID
    tool_name: str
    summary: str
    status: str
    expires_at: datetime


class AgentChatResponse(BaseModel):
    reply: str
    intent: str
    detected_language: str
    grounded: bool
    sources: list[dict[str, Any]] = Field(default_factory=list)
    tool_calls: list[ToolCallRecordOut] = Field(default_factory=list)
    pending_confirmations: list[PendingConfirmationOut] = Field(default_factory=list)
    model: str
    provider: str
    request_id: str
    latency_ms: int = Field(ge=0)
    usage: UsageResponse
    messages_remaining: int | None = None


class ConfirmActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool


class ConfirmActionResponse(BaseModel):
    action_id: UUID
    tool_name: str
    status: Literal["pending", "confirmed", "cancelled", "expired"]
    summary: str
    result: dict[str, Any] | None = None
    decided_at: datetime | None = None


class AgentToolInfoOut(BaseModel):
    name: str
    description: str
    mutating: bool
    allowed_actors: list[str]
    parameters: dict[str, Any]
    required: list[str]


class AgentSourceConfigOut(BaseModel):
    source_key: str
    label: str
    description: str
    is_enabled: bool
    updated_by_id: int | None = None


class AgentToolConfigOut(BaseModel):
    tool_name: str
    description: str
    mutating: bool
    is_enabled: bool
    allowed_actors: list[Literal["visitor", "candidat", "responsable"]]
    max_allowed_actors: list[Literal["visitor", "candidat", "responsable"]]
    updated_by_id: int | None = None


class AgentConfigResponse(BaseModel):
    sources: list[AgentSourceConfigOut]
    tools: list[AgentToolConfigOut]


class AgentSourceConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_enabled: bool


class AgentToolConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_enabled: bool
    allowed_actors: list[Literal["visitor", "candidat", "responsable"]] | None = None


class FormationRecommendationOut(BaseModel):
    formation_id: int
    code: str
    name: str
    kind: str
    institution: str
    score: int
    eligibility_status: Literal["eligible", "a_verifier", "prerequis_non_remplis"]
    matched_criteria: list[str]
    prerequisites_to_check: list[str]
    specialties: list[str]
    tuition_preview: str | None = None
    justification: str
    is_demo: bool


class RecommendationsResponse(BaseModel):
    profile_complete: bool
    profile_used: dict[str, Any]
    recommendations: list[FormationRecommendationOut]
