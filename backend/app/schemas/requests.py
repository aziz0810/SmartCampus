"""API contracts for pre-registrations (SA-74), equivalences (SA-70/71/72)
and appointments (SA-75)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.applications import (
    APPOINTMENT_MODES,
    EQUIVALENCE_STATUSES,
    PREREGISTRATION_STATUSES,
)
from app.schemas.catalog import ACADEMIC_YEAR_PATTERN


def _not_blank(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise ValueError("Value must not be blank.")
    return value.strip() if value is not None else None


class HistoryEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_status: str | None
    to_status: str
    actor_id: int | None
    reason: str | None
    changed_at: datetime


class SubmitRequest(BaseModel):
    """Submitting a file requires the candidate's explicit consent."""

    model_config = ConfigDict(extra="forbid")

    consent: Literal[True]


class TransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_status: str = Field(min_length=1, max_length=20)
    reason: str | None = Field(default=None, max_length=2000)

    _strip = field_validator("reason")(_not_blank)


# --- Pré-inscription (SA-74) ---------------------------------------------------


class PreregistrationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    formation_id: int = Field(gt=0)
    specialty_id: int | None = Field(default=None, gt=0)
    academic_year: str | None = Field(default=None, pattern=ACADEMIC_YEAR_PATTERN)


class PreregistrationOut(BaseModel):
    id: int
    candidate_id: int
    formation_id: int
    formation_name: str
    institution_code: str
    specialty_id: int | None
    academic_year: str | None
    status: Literal[PREREGISTRATION_STATUSES]  # type: ignore[valid-type]
    consent_at: datetime | None
    submitted_at: datetime | None
    decided_at: datetime | None
    decision_reason: str | None
    created_at: datetime
    history: list[HistoryEntryOut] = []


# --- Équivalence (SA-70, SA-71, SA-72) ------------------------------------------


class EquivalenceCourseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    credits: Decimal | None = Field(default=None, ge=0, le=60, decimal_places=1)
    hours: int | None = Field(default=None, ge=0, le=1000)
    grade: Decimal | None = Field(default=None, ge=0, le=20, decimal_places=2)
    academic_year: str | None = Field(default=None, pattern=ACADEMIC_YEAR_PATTERN)
    description: str | None = Field(default=None, max_length=2000)

    _strip = field_validator("name")(_not_blank)


class EquivalenceCourseOut(EquivalenceCourseIn):
    model_config = ConfigDict(from_attributes=True)

    id: int


class EquivalenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_formation_id: int = Field(gt=0)
    target_entry_year: int = Field(ge=1, le=10)
    qualification_id: int | None = Field(default=None, gt=0)
    previous_institution: str | None = Field(default=None, max_length=255)
    courses: list[EquivalenceCourseIn] = Field(default_factory=list, max_length=80)


class EquivalenceCoursesReplace(BaseModel):
    """Replace the declared courses (allowed while BROUILLON or INCOMPLETE)."""

    model_config = ConfigDict(extra="forbid")

    courses: list[EquivalenceCourseIn] = Field(max_length=80)


class EquivalenceOut(BaseModel):
    id: int
    candidate_id: int
    target_formation_id: int
    target_formation_name: str
    institution_code: str
    target_entry_year: int | None
    qualification_id: int | None
    previous_institution: str | None
    status: Literal[EQUIVALENCE_STATUSES]  # type: ignore[valid-type]
    consent_at: datetime | None
    submitted_at: datetime | None
    decided_at: datetime | None
    decided_by_id: int | None
    decision_reason: str | None
    created_at: datetime
    courses: list[EquivalenceCourseOut] = []
    history: list[HistoryEntryOut] = []


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program_id: int = Field(gt=0)


class SubjectMatchOut(BaseModel):
    subject_id: int
    subject_code: str
    subject_name: str
    semester: int
    credits: Decimal
    status: Literal["valide", "partiel", "non_couvert"]
    matched_course: str | None = None
    similarity: float | None = None
    reasons: list[str] = []


class AnalysisOut(BaseModel):
    equivalence_request_id: int
    program_id: int
    coverage: Decimal
    required_credits: Decimal
    validated_credits: Decimal
    # A proposal only: the official decision is taken by a responsable.
    suggested_decision: Literal["ACCEPTEE", "PARTIELLE", "REFUSEE"]
    human_decision_required: Literal[True] = True
    summary: str
    details: list[SubjectMatchOut]
    generated_at: datetime


# --- Rendez-vous (SA-75) --------------------------------------------------------


class SlotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution_code: str = Field(min_length=1, max_length=20)
    starts_at: datetime
    ends_at: datetime
    mode: Literal[APPOINTMENT_MODES] = "presentiel"  # type: ignore[valid-type]

    @model_validator(mode="after")
    def check_times(self) -> "SlotCreate":
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("Dates must include a timezone (ex. 2026-12-10T09:00:00+01:00).")
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at.")
        return self


class SlotOut(BaseModel):
    id: int
    institution_code: str
    staff_user_id: int
    starts_at: datetime
    ends_at: datetime
    mode: str
    is_open: bool
    available: bool


class AppointmentCreate(BaseModel):
    """Candidate: books (and thereby confirms) a slot.
    Responsable: proposes a slot to ``candidate_id``, who confirms later."""

    model_config = ConfigDict(extra="forbid")

    slot_id: int = Field(gt=0)
    preregistration_id: int | None = Field(default=None, gt=0)
    candidate_id: int | None = Field(default=None, gt=0)


class AppointmentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["confirm", "cancel", "done", "absent"]
    reason: str | None = Field(default=None, max_length=2000)

    _strip = field_validator("reason")(_not_blank)


class AppointmentOut(BaseModel):
    id: int
    candidate_id: int
    preregistration_id: int | None
    slot: SlotOut
    status: str
    confirmed_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    history: list[HistoryEntryOut] = []

