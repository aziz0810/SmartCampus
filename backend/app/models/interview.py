"""Question bank and evaluation criteria (SA-78), interactive interview (SA-79).

``InterviewQuestion`` / ``InterviewCriterion``: the bank responsables maintain,
with weighted criteria and expected indicators that the evaluation (SA-80)
uses. ``InterviewSession`` / ``InterviewAnswer``: one interactive written
interview of a candidate for a pre-registration, question after question.
Scoring and the report are out of scope here (SA-80).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, ProvenanceMixin, TimestampMixin

QUESTION_CATEGORIES = ("motivation", "projet", "connaissances", "raisonnement", "communication")
FORMATION_KINDS = ("licence", "prepa", "ingenieur", "master")
SESSION_STATUSES = ("EN_COURS", "TERMINE", "ABANDONNE")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class InterviewQuestion(ProvenanceMixin, TimestampMixin, Base):
    __tablename__ = "interview_question"
    __table_args__ = (
        CheckConstraint(_in_list("category", QUESTION_CATEGORIES), name="category_allowed"),
        CheckConstraint(
            f"formation_kind IS NULL OR {_in_list('formation_kind', FORMATION_KINDS)}",
            name="formation_kind_allowed",
        ),
        CheckConstraint("difficulty BETWEEN 1 AND 3", name="difficulty_range"),
        CheckConstraint("length(btrim(prompt)) > 0", name="prompt_non_empty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # NULL = shared by every institution (only administration may edit it).
    institution_id: Mapped[int | None] = mapped_column(
        ForeignKey("institution.id", ondelete="RESTRICT"), index=True
    )
    # NULL = asked whatever the formation type.
    formation_kind: Mapped[str | None] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(20))
    prompt: Mapped[str] = mapped_column(Text)
    follow_up: Mapped[str | None] = mapped_column(Text)
    difficulty: Mapped[int] = mapped_column(SmallInteger, server_default=text("1"))
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), index=True
    )


class InterviewCriterion(Base):
    __tablename__ = "interview_criterion"
    __table_args__ = (
        CheckConstraint("weight > 0", name="weight_positive"),
        CheckConstraint("length(btrim(label)) > 0", name="label_non_empty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(
        ForeignKey("interview_question.id", ondelete="CASCADE"), index=True
    )
    label: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    weight: Mapped[Decimal] = mapped_column(Numeric(3, 1), server_default=text("1"))
    # What a good answer is expected to mention (used by the evaluation, SA-80).
    indicators: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))


class InterviewSession(TimestampMixin, Base):
    __tablename__ = "interview_session"
    __table_args__ = (
        CheckConstraint(_in_list("status", SESSION_STATUSES), name="status_allowed"),
        CheckConstraint("status = 'EN_COURS' OR completed_at IS NOT NULL", name="closed_has_date"),
        Index(
            "uq_interview_session_one_active",
            "preregistration_id",
            unique=True,
            postgresql_where=text("status = 'EN_COURS'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    preregistration_id: Mapped[int] = mapped_column(
        ForeignKey("preregistration.id", ondelete="RESTRICT"), index=True
    )
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(20), server_default="EN_COURS")
    # Ordered question ids chosen at start, and why (personalisation trace).
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    current_index: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    awaiting_follow_up: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InterviewAnswer(Base):
    __tablename__ = "interview_answer"
    __table_args__ = (
        CheckConstraint("length(btrim(answer)) > 0", name="answer_non_empty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("interview_session.id", ondelete="CASCADE"), index=True
    )
    question_id: Mapped[int] = mapped_column(
        ForeignKey("interview_question.id", ondelete="RESTRICT"), index=True
    )
    is_follow_up: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    prompt_shown: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    answered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
