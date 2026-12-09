"""Question bank (SA-78) and interactive written interview (SA-79).

Personalisation is deterministic and explainable: for each category the
question whose tags best match the candidate's profile (favourite subjects,
interests, career goal) is chosen, preferring questions written for the
formation type; the plan stores the matched tags. Adaptivity: a short answer
to a question that has a follow-up triggers that follow-up once before
moving on. Scoring and the report (SA-80) are in ``app.services.interview_report``.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.auth.roles import effective_staff_permissions
from app.models.applications import CandidateProfile, Preregistration
from app.models.catalog import Formation, Institution
from app.models.identity import AppUser
from app.models.interview import (
    FORMATION_KINDS,
    QUESTION_CATEGORIES,
    InterviewAnswer,
    InterviewCriterion,
    InterviewQuestion,
    InterviewSession,
)
from app.schemas.interviews import (
    CriterionIn,
    InterviewReportOut,
    CriterionOut,
    CurrentPrompt,
    PlanEntry,
    QuestionCreate,
    QuestionOut,
    QuestionUpdate,
    SessionOut,
    TranscriptEntry,
)
from app.services.interview_report import build_report
from app.services.request_common import (
    READ_PERMISSIONS,
    RequestConflict,
    RequestForbidden,
    RequestInvalid,
    RequestNotFound,
    ensure_can_read,
    is_staff,
    now,
    require_staff,
    staff_institution_ids,
)

BANK_PERMISSIONS = frozenset({"entretien", "academique", "administration"})
INTERVIEW_STAGES = ("SOUMISE", "QCM_EN_ATTENTE", "QCM_TERMINE", "ENTRETIEN")
FOLLOW_UP_MIN_WORDS = 15
MIN_QUESTIONS = 3


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _words(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", _norm(text)) if len(w) > 2}


def formation_kind_key(kind: str | None) -> str | None:
    """Map catalog labels (``Licence``, ``Ingénierie``…) to bank formation kinds."""
    if not kind:
        return None
    value = _norm(kind)
    if value.startswith("ing"):
        return "ingenieur"
    if value.startswith("prep"):
        return "prepa"
    return value if value in FORMATION_KINDS else None


# --- SA-78: banque de questions ---------------------------------------------------


def _question_out(db: Session, q: InterviewQuestion) -> QuestionOut:
    code = db.scalar(select(Institution.code).where(Institution.id == q.institution_id)) if q.institution_id else None
    criteria = db.scalars(
        select(InterviewCriterion).where(InterviewCriterion.question_id == q.id).order_by(InterviewCriterion.id)
    )
    return QuestionOut(
        id=q.id, institution_code=code, formation_kind=q.formation_kind, category=q.category,
        prompt=q.prompt, follow_up=q.follow_up, difficulty=q.difficulty, tags=list(q.tags or []),
        is_active=q.is_active, is_demo=q.is_demo,
        criteria=[CriterionOut.model_validate(c) for c in criteria],
    )


def _can_edit(db: Session, user: AppUser, institution_id: int | None) -> None:
    if not is_staff(user):
        raise RequestForbidden
    if institution_id is None:
        # Shared questions concern every institution: administration only.
        if "administration" not in effective_staff_permissions(db, user):
            raise RequestForbidden
        return
    require_staff(db, user, institution_id, BANK_PERMISSIONS)


def _set_criteria(db: Session, question_id: int, criteria: list[CriterionIn]) -> None:
    db.execute(delete(InterviewCriterion).where(InterviewCriterion.question_id == question_id))
    for c in criteria:
        db.add(InterviewCriterion(question_id=question_id, **c.model_dump()))


def list_questions(db: Session, user: AppUser, *, category: str | None,
                   formation_kind: str | None, active: bool | None) -> list[QuestionOut]:
    if not is_staff(user):
        raise RequestForbidden
    institutions = staff_institution_ids(db, user, READ_PERMISSIONS)
    if not institutions:
        raise RequestForbidden
    statement = select(InterviewQuestion).where(
        or_(InterviewQuestion.institution_id.is_(None), InterviewQuestion.institution_id.in_(institutions))
    )
    if category:
        statement = statement.where(InterviewQuestion.category == category)
    if formation_kind:
        statement = statement.where(InterviewQuestion.formation_kind == formation_kind)
    if active is not None:
        statement = statement.where(InterviewQuestion.is_active.is_(active))
    statement = statement.order_by(InterviewQuestion.category, InterviewQuestion.id)
    return [_question_out(db, q) for q in db.scalars(statement)]


def create_question(db: Session, user: AppUser, data: QuestionCreate) -> QuestionOut:
    institution_id = None
    if data.institution_code:
        institution_id = db.scalar(
            select(Institution.id).where(func.lower(Institution.code) == data.institution_code.lower())
        )
        if institution_id is None:
            raise RequestNotFound
    _can_edit(db, user, institution_id)
    question = InterviewQuestion(
        institution_id=institution_id, formation_kind=data.formation_kind, category=data.category,
        prompt=data.prompt, follow_up=data.follow_up, difficulty=data.difficulty, tags=data.tags,
        created_by_id=user.id,
    )
    db.add(question)
    db.flush()
    _set_criteria(db, question.id, data.criteria)
    db.commit()
    return _question_out(db, question)


def update_question(db: Session, user: AppUser, question_id: int, data: QuestionUpdate) -> QuestionOut:
    question = db.get(InterviewQuestion, question_id)
    if question is None:
        raise RequestNotFound
    _can_edit(db, user, question.institution_id)
    changes = data.model_dump(exclude_unset=True)
    criteria = changes.pop("criteria", None)
    for field, value in changes.items():
        if field in {"category", "prompt", "difficulty", "tags", "is_active"} and value is None:
            raise RequestInvalid(f"Le champ {field} ne peut pas être vide.")
        setattr(question, field, value)
    if criteria is not None:
        _set_criteria(db, question.id, data.criteria or [])
    db.commit()
    return _question_out(db, question)


# --- SA-79: entretien interactif -----------------------------------------------------


def _profile_keywords(db: Session, candidate_id: int) -> set[str]:
    profile = db.scalar(select(CandidateProfile).where(CandidateProfile.user_id == candidate_id))
    if profile is None:
        return set()
    parts = [*(profile.favorite_subjects or []), *(profile.interests or []), profile.career_goal or ""]
    return set().union(*(_words(p) for p in parts)) if parts else set()


def plan_questions(db: Session, formation: Formation, candidate_id: int) -> list[dict]:
    """One question per category, best profile match first (explainable)."""
    kind = formation_kind_key(formation.kind)
    keywords = _profile_keywords(db, candidate_id)
    candidates = list(db.scalars(
        select(InterviewQuestion).where(
            InterviewQuestion.is_active.is_(True),
            or_(InterviewQuestion.institution_id.is_(None),
                InterviewQuestion.institution_id == formation.institution_id),
            or_(InterviewQuestion.formation_kind.is_(None), InterviewQuestion.formation_kind == kind),
        )
    ))
    plan = []
    for category in QUESTION_CATEGORIES:
        pool = [q for q in candidates if q.category == category]
        if not pool:
            continue

        def rank(q: InterviewQuestion):
            matched = keywords & {_norm(t) for t in (q.tags or [])}
            return (-len(matched), q.formation_kind is None, q.difficulty, q.id), sorted(matched)

        best = min(pool, key=lambda q: rank(q)[0])
        plan.append({"question_id": best.id, "category": category, "matched_tags": rank(best)[1]})
    return plan


def _load_prereg(db: Session, preregistration_id: int) -> tuple[Preregistration, Formation]:
    row = db.execute(
        select(Preregistration, Formation).join(Formation, Formation.id == Preregistration.formation_id)
        .where(Preregistration.id == preregistration_id)
    ).first()
    if row is None:
        raise RequestNotFound
    return row[0], row[1]


def _load_session(db: Session, session_id: int, *, lock: bool = False) -> tuple[InterviewSession, Formation]:
    statement = (
        select(InterviewSession, Formation)
        .join(Preregistration, Preregistration.id == InterviewSession.preregistration_id)
        .join(Formation, Formation.id == Preregistration.formation_id)
        .where(InterviewSession.id == session_id)
    )
    if lock:
        statement = statement.with_for_update(of=InterviewSession)
    row = db.execute(statement).first()
    if row is None:
        raise RequestNotFound
    return row[0], row[1]


def _session_out(db: Session, session: InterviewSession) -> SessionOut:
    answers = list(db.scalars(
        select(InterviewAnswer).where(InterviewAnswer.session_id == session.id).order_by(InterviewAnswer.id)
    ))
    categories = {p["question_id"]: p["category"] for p in session.plan}
    current = None
    if session.status == "EN_COURS" and session.current_index < len(session.plan):
        question = db.get(InterviewQuestion, session.plan[session.current_index]["question_id"])
        follow = session.awaiting_follow_up and bool(question.follow_up)
        current = CurrentPrompt(
            question_id=question.id, category=question.category,
            text=question.follow_up if follow else question.prompt, is_follow_up=follow,
            number=session.current_index + 1, total=len(session.plan),
        )
    return SessionOut(
        id=session.id, preregistration_id=session.preregistration_id, candidate_id=session.candidate_id,
        status=session.status, created_at=session.created_at, completed_at=session.completed_at,
        answered=session.current_index, total=len(session.plan), current=current,
        plan=[PlanEntry.model_validate(p) for p in session.plan],
        transcript=[
            TranscriptEntry(question_id=a.question_id, category=categories.get(a.question_id, ""),
                            is_follow_up=a.is_follow_up, prompt=a.prompt_shown, answer=a.answer,
                            answered_at=a.answered_at)
            for a in answers
        ],
    )


def start(db: Session, candidate: AppUser, preregistration_id: int) -> SessionOut:
    prereg, formation = _load_prereg(db, preregistration_id)
    if prereg.candidate_id != candidate.id:
        raise RequestNotFound
    if prereg.status not in INTERVIEW_STAGES:
        raise RequestConflict("L'entretien n'est possible qu'après la soumission de la préinscription.")
    active = db.scalar(select(InterviewSession.id).where(
        InterviewSession.preregistration_id == prereg.id, InterviewSession.status == "EN_COURS"))
    if active is not None:
        raise RequestConflict("Un entretien est déjà en cours pour cette préinscription.")
    plan = plan_questions(db, formation, candidate.id)
    if len(plan) < MIN_QUESTIONS:
        raise RequestConflict("La banque de questions ne couvre pas encore cette formation.")
    session = InterviewSession(preregistration_id=prereg.id, candidate_id=candidate.id, plan=plan)
    db.add(session)
    db.commit()
    db.refresh(session)
    return _session_out(db, session)


def get(db: Session, user: AppUser, session_id: int) -> SessionOut:
    session, formation = _load_session(db, session_id)
    ensure_can_read(db, user, candidate_id=session.candidate_id, institution_id=formation.institution_id)
    return _session_out(db, session)


def list_for_preregistration(db: Session, user: AppUser, preregistration_id: int) -> list[SessionOut]:
    prereg, formation = _load_prereg(db, preregistration_id)
    ensure_can_read(db, user, candidate_id=prereg.candidate_id, institution_id=formation.institution_id)
    sessions = db.scalars(select(InterviewSession).where(
        InterviewSession.preregistration_id == prereg.id).order_by(InterviewSession.id))
    return [_session_out(db, s) for s in sessions]


def _own_active(db: Session, candidate: AppUser, session_id: int) -> InterviewSession:
    session, _ = _load_session(db, session_id, lock=True)
    if session.candidate_id != candidate.id:
        raise RequestNotFound
    if session.status != "EN_COURS":
        raise RequestConflict("Cet entretien est terminé.")
    return session


def answer(db: Session, candidate: AppUser, session_id: int, text: str) -> SessionOut:
    session = _own_active(db, candidate, session_id)
    question = db.get(InterviewQuestion, session.plan[session.current_index]["question_id"])
    is_follow_up = session.awaiting_follow_up and bool(question.follow_up)
    db.add(InterviewAnswer(
        session_id=session.id, question_id=question.id, is_follow_up=is_follow_up,
        prompt_shown=question.follow_up if is_follow_up else question.prompt, answer=text,
    ))
    too_short = len(text.split()) < FOLLOW_UP_MIN_WORDS
    if not is_follow_up and question.follow_up and too_short:
        session.awaiting_follow_up = True  # ask the follow-up once, then move on
    else:
        session.awaiting_follow_up = False
        session.current_index += 1
        if session.current_index >= len(session.plan):
            session.status, session.completed_at = "TERMINE", now()
    db.commit()
    db.refresh(session)
    return _session_out(db, session)


def abandon(db: Session, candidate: AppUser, session_id: int) -> SessionOut:
    session = _own_active(db, candidate, session_id)
    session.status, session.completed_at = "ABANDONNE", now()
    db.commit()
    db.refresh(session)
    return _session_out(db, session)



def report(db: Session, user: AppUser, session_id: int) -> InterviewReportOut:
    """SA-80: the evaluation report, once the interview is finished or abandoned."""
    session, formation = _load_session(db, session_id)
    ensure_can_read(db, user, candidate_id=session.candidate_id, institution_id=formation.institution_id)
    if session.status == "EN_COURS":
        raise RequestConflict("Le rapport est disponible une fois l'entretien terminé.")
    return InterviewReportOut.model_validate(build_report(db, session))
