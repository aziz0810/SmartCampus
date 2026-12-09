"""Question bank (SA-78), interactive interview (SA-79) and its report (SA-80) under /api/v1."""

from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.dependencies import CandidateUser, CurrentUser, ResponsibleUser
from app.db import get_db
from app.models.interview import FORMATION_KINDS, QUESTION_CATEGORIES
from app.schemas.interviews import (
    AnswerIn,
    InterviewReportOut,
    QuestionCreate,
    QuestionOut,
    QuestionUpdate,
    SessionOut,
)
from app.services import interviews as service
from app.services.request_common import RequestConflict, RequestForbidden, RequestInvalid, RequestNotFound

router = APIRouter(prefix="/api/v1", tags=["entretien"])
DbSession = Annotated[Session, Depends(get_db)]
_ERRORS = (RequestNotFound, RequestForbidden, RequestConflict, RequestInvalid)


def _raise(error: Exception) -> NoReturn:
    if isinstance(error, RequestNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ressource introuvable.") from error
    if isinstance(error, RequestForbidden):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Permission insuffisante pour cette opération.") from error
    if isinstance(error, RequestConflict):
        raise HTTPException(status.HTTP_409_CONFLICT, error.message) from error
    raise HTTPException(422, error.message) from error


# --- SA-78: banque de questions (responsables) ------------------------------------


@router.get("/interview-questions", response_model=list[QuestionOut])
def list_questions(
    user: ResponsibleUser, db: DbSession,
    category: Annotated[str | None, Query(description=" / ".join(QUESTION_CATEGORIES))] = None,
    formation_kind: Annotated[str | None, Query(description=" / ".join(FORMATION_KINDS))] = None,
    active: bool | None = None,
):
    try:
        return service.list_questions(db, user, category=category, formation_kind=formation_kind, active=active)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/interview-questions", response_model=QuestionOut, status_code=201)
def create_question(payload: QuestionCreate, user: ResponsibleUser, db: DbSession):
    try:
        return service.create_question(db, user, payload)
    except _ERRORS as exc:
        _raise(exc)


@router.patch("/interview-questions/{question_id}", response_model=QuestionOut)
def update_question(question_id: int, payload: QuestionUpdate, user: ResponsibleUser, db: DbSession):
    try:
        return service.update_question(db, user, question_id, payload)
    except _ERRORS as exc:
        _raise(exc)


# --- SA-79: entretien interactif ---------------------------------------------------------


@router.post("/preregistrations/{preregistration_id}/interview-sessions", response_model=SessionOut, status_code=201)
def start_interview(preregistration_id: int, user: CandidateUser, db: DbSession):
    try:
        return service.start(db, user, preregistration_id)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/preregistrations/{preregistration_id}/interview-sessions", response_model=list[SessionOut])
def list_interviews(preregistration_id: int, user: CurrentUser, db: DbSession):
    try:
        return service.list_for_preregistration(db, user, preregistration_id)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/interview-sessions/{session_id}", response_model=SessionOut)
def get_interview(session_id: int, user: CurrentUser, db: DbSession):
    try:
        return service.get(db, user, session_id)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/interview-sessions/{session_id}/answers", response_model=SessionOut)
def answer_interview(session_id: int, payload: AnswerIn, user: CandidateUser, db: DbSession):
    try:
        return service.answer(db, user, session_id, payload.answer)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/interview-sessions/{session_id}/abandon", response_model=SessionOut)
def abandon_interview(session_id: int, user: CandidateUser, db: DbSession):
    try:
        return service.abandon(db, user, session_id)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/interview-sessions/{session_id}/report", response_model=InterviewReportOut)
def interview_report(session_id: int, user: CurrentUser, db: DbSession):
    """Rapport d'évaluation (SA-80) : niveau, points forts, difficultés et réponses à vérifier."""
    try:
        return service.report(db, user, session_id)
    except _ERRORS as exc:
        _raise(exc)
