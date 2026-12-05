"""Public catalog API contracts (SA-20 formations/programmes, SA-21 fees/admission)."""

from __future__ import annotations

from decimal import Decimal
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

T = TypeVar("T")

ACADEMIC_YEAR_PATTERN = r"^\d{4}-\d{4}$"


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    size: int


class InstitutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    website_url: str | None = None


class InstitutionRef(BaseModel):
    code: str
    name: str


class FormationRef(BaseModel):
    id: int
    code: str
    name: str
    kind: str


class SpecialtyRef(BaseModel):
    id: int
    code: str
    name: str


class FormationSummary(BaseModel):
    id: int
    code: str
    name: str
    kind: str
    institution: InstitutionRef
    # Demo rows are fictional and must never be presented as official data.
    is_demo: bool


class SpecialtyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    description: str | None = None


class PrerequisiteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    specialty_id: int | None = None
    description: str


class FormationDetail(FormationSummary):
    description: str | None = None
    source_note: str | None = None
    specialties: list[SpecialtyOut]
    prerequisites: list[PrerequisiteOut]


class ProgramSummary(BaseModel):
    id: int
    academic_year: str
    duration_semesters: int
    specialty: SpecialtyRef
    formation: FormationRef
    institution: InstitutionRef
    is_demo: bool


class ProgramSubjectOut(BaseModel):
    subject_id: int
    code: str
    name: str
    semester: int
    credits: Decimal
    is_optional: bool


class ProgramDetail(ProgramSummary):
    description: str | None = None
    source_note: str | None = None
    subjects: list[ProgramSubjectOut]


class TuitionFeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    academic_year: str
    fee_type: str
    amount: Decimal
    currency: str
    is_demo: bool
    source_note: str | None = None


class QualificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    kind: str
    field: str | None = None


class AdmissionConditionOut(BaseModel):
    id: int
    specialty_id: int | None = None
    entry_year: int
    route: str
    min_average: Decimal | None = None
    selection_method: str | None = None
    academic_year: str | None = None
    description: str
    accepted_qualifications: list[QualificationOut]
    is_demo: bool
    source_note: str | None = None


# --- Management (responsable académique / administration) -----------------


def _not_null(value):
    # Only runs when the client sends the field: an explicit null is refused.
    if value is None:
        raise ValueError("Value must not be null.")
    return value


def _not_blank(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise ValueError("Value must not be blank.")
    return value


class FormationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution_code: str = Field(min_length=1, max_length=20)
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=255)
    kind: str = Field(min_length=1, max_length=50)
    description: str | None = None
    source_note: str | None = None

    _check_blank = field_validator("institution_code", "code", "name", "kind")(_not_blank)


class FormationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    kind: str | None = Field(default=None, min_length=1, max_length=50)
    description: str | None = None
    source_note: str | None = None

    _check_blank = field_validator("name", "kind")(_not_blank)
    _check_null = field_validator("name", "kind", mode="before")(_not_null)


class ProgramCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    specialty_id: int = Field(gt=0)
    academic_year: str = Field(pattern=ACADEMIC_YEAR_PATTERN)
    duration_semesters: int = Field(gt=0, le=20)
    description: str | None = None
    source_note: str | None = None


class ProgramUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_semesters: int | None = Field(default=None, gt=0, le=20)
    description: str | None = None
    source_note: str | None = None

    _check_null = field_validator("duration_semesters", mode="before")(_not_null)
