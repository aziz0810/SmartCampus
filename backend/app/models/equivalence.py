"""Equivalence file content and analysis (SA-70, SA-71, SA-72).

``EquivalenceCourse``: courses the candidate already followed, declared in
the equivalence file. ``EquivalenceAnalysis``: the automatic comparison with a
target programme and the resulting report. The analysis only *proposes* a
decision; the official decision stays on ``equivalence_request`` and is taken
by a responsable with a reason.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, SmallInteger, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

SUGGESTED_DECISIONS = ("ACCEPTEE", "PARTIELLE", "REFUSEE")


class EquivalenceCourse(TimestampMixin, Base):
    __tablename__ = "equivalence_course"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_non_empty"),
        CheckConstraint("credits IS NULL OR credits >= 0", name="credits_non_negative"),
        CheckConstraint("hours IS NULL OR hours >= 0", name="hours_non_negative"),
        CheckConstraint("grade IS NULL OR (grade >= 0 AND grade <= 20)", name="grade_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    equivalence_request_id: Mapped[int] = mapped_column(
        ForeignKey(
            "equivalence_request.id",
            ondelete="CASCADE",
            name="fk_equivalence_course_request",
        ),
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255))
    credits: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    hours: Mapped[int | None] = mapped_column(SmallInteger)
    grade: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    academic_year: Mapped[str | None] = mapped_column(String(9))
    description: Mapped[str | None] = mapped_column(Text)


class EquivalenceAnalysis(Base):
    """Latest automatic comparison for a request (one row, replaced on re-run)."""

    __tablename__ = "equivalence_analysis"
    __table_args__ = (
        CheckConstraint(
            "suggested_decision IN ('ACCEPTEE', 'PARTIELLE', 'REFUSEE')",
            name="suggested_decision_allowed",
        ),
        CheckConstraint("coverage >= 0 AND coverage <= 1", name="coverage_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    equivalence_request_id: Mapped[int] = mapped_column(
        ForeignKey(
            "equivalence_request.id",
            ondelete="CASCADE",
            name="fk_equivalence_analysis_request",
        ),
        unique=True,
    )
    program_id: Mapped[int] = mapped_column(ForeignKey("program.id", ondelete="RESTRICT"), index=True)
    coverage: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    required_credits: Mapped[Decimal] = mapped_column(Numeric(6, 1))
    validated_credits: Mapped[Decimal] = mapped_column(Numeric(6, 1))
    suggested_decision: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text)
    details: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    generated_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), index=True
    )
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
