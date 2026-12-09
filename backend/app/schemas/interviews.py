"""API contracts for the question bank (SA-78), the interactive interview (SA-79)
and its evaluation report (SA-80)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.interview import FORMATION_KINDS, QUESTION_CATEGORIES

Category = Literal[QUESTION_CATEGORIES]  # type: ignore[valid-type]
FormationKind = Literal[FORMATION_KINDS]  # type: ignore[valid-type]


def _clean_list(values: list[str]) -> list[str]:
    cleaned = [v.strip().lower() for v in values if v and v.strip()]
    return list(dict.fromkeys(cleaned))


def _not_blank(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise ValueError("Value must not be blank.")
    return value.strip() if value is not None else None


class CriterionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    weight: Decimal = Field(default=Decimal("1"), gt=0, le=10, decimal_places=1)
    indicators: list[str] = Field(default_factory=list, max_length=20)

    _strip = field_validator("label")(_not_blank)
    _clean = field_validator("indicators")(_clean_list)


class CriterionOut(CriterionIn):
    model_config = ConfigDict(from_attributes=True)

    id: int


class QuestionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution_code: str | None = Field(
        default=None, max_length=20, description="Établissement ; vide = question partagée (administration)"
    )
    formation_kind: FormationKind | None = None
    category: Category
    prompt: str = Field(min_length=5, max_length=2000)
    follow_up: str | None = Field(default=None, max_length=2000)
    difficulty: int = Field(default=1, ge=1, le=3)
    tags: list[str] = Field(default_factory=list, max_length=20)
    criteria: list[CriterionIn] = Field(min_length=1, max_length=10)

    _strip = field_validator("prompt", "follow_up")(_not_blank)
    _clean = field_validator("tags")(_clean_list)


class QuestionUpdate(BaseModel):
    """Replace any field; ``criteria`` replaces the whole list when given."""

    model_config = ConfigDict(extra="forbid")

    category: Category | None = None
    formation_kind: FormationKind | None = None
    prompt: str | None = Field(default=None, min_length=5, max_length=2000)
    follow_up: str | None = Field(default=None, max_length=2000)
    difficulty: int | None = Field(default=None, ge=1, le=3)
    tags: list[str] | None = Field(default=None, max_length=20)
    is_active: bool | None = None
    criteria: list[CriterionIn] | None = Field(default=None, min_length=1, max_length=10)

    _strip = field_validator("prompt", "follow_up")(_not_blank)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _clean_list(value)


class QuestionOut(BaseModel):
    id: int
    institution_code: str | None
    formation_kind: str | None
    category: str
    prompt: str
    follow_up: str | None
    difficulty: int
    tags: list[str]
    is_active: bool
    is_demo: bool
    criteria: list[CriterionOut]


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=3000)

    _strip = field_validator("answer")(_not_blank)


class CurrentPrompt(BaseModel):
    question_id: int
    category: str
    text: str
    is_follow_up: bool
    number: int
    total: int


class TranscriptEntry(BaseModel):
    question_id: int
    category: str
    is_follow_up: bool
    prompt: str
    answer: str
    answered_at: datetime


class PlanEntry(BaseModel):
    question_id: int
    category: str
    matched_tags: list[str]


class SessionOut(BaseModel):
    id: int
    preregistration_id: int
    candidate_id: int
    status: str
    created_at: datetime
    completed_at: datetime | None
    answered: int
    total: int
    current: CurrentPrompt | None
    plan: list[PlanEntry]
    transcript: list[TranscriptEntry]


# --- SA-80: evaluation report ------------------------------------------------------


class CriterionResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    label: str
    weight: float
    score: float | None  # 0..4, None when the answer is not evaluated
    found: list[str]
    missing: list[str]


class QuestionResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    question_id: int
    category: str
    prompt: str
    answer: str
    score: float | None  # 0..4
    reliable: bool
    reason: str | None  # why the answer must be checked by a responsable
    criteria: list[CriterionResultOut]


class InterviewReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_id: int
    status: str
    level: str  # solide | satisfaisant | fragile | insuffisant | non évaluable
    score: int | None  # 0..100
    evaluated: int
    to_check: int
    strengths: list[str]
    difficulties: list[str]
    summary: str
    questions: list[QuestionResultOut]
    notice: str
