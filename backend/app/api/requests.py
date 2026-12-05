"""Pre-registrations (SA-74), equivalences (SA-70/71/72) and appointments (SA-75).

Routes follow the API design (doc 3): POST creates a draft, ``/submit``
requires consent, ``/transitions`` is for responsables, ``/withdraw`` lets the
candidate abandon. Candidates only see their own files (404 otherwise);
responsables need a permission on the institution concerned (403 otherwise).
"""

from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.dependencies import CandidateUser, CurrentUser, ResponsibleUser
from app.db import get_db
from app.models.applications import APPOINTMENT_STATUSES, EQUIVALENCE_STATUSES, PREREGISTRATION_STATUSES
from app.schemas.catalog import Page
from app.schemas.requests import (
    AnalysisOut,
    AnalysisRequest,
    AppointmentAction,
    AppointmentCreate,
    AppointmentOut,
    EquivalenceCoursesReplace,
    EquivalenceCreate,
    EquivalenceOut,
    PreregistrationCreate,
    PreregistrationOut,
    SlotCreate,
    SlotOut,
    SubmitRequest,
    TransitionRequest,
)
from app.services import appointments, equivalences, preregistrations
from app.services.request_common import RequestConflict, RequestForbidden, RequestInvalid, RequestNotFound

router = APIRouter(prefix="/api/v1", tags=["préinscriptions, équivalences, rendez-vous"])

DbSession = Annotated[Session, Depends(get_db)]
PageNumber = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]
_ERRORS = (RequestNotFound, RequestForbidden, RequestConflict, RequestInvalid)


def _raise(error: Exception) -> NoReturn:
    if isinstance(error, RequestNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ressource introuvable.") from error
    if isinstance(error, RequestForbidden):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Permission insuffisante pour cette opération.") from error
    if isinstance(error, RequestConflict):
        raise HTTPException(status.HTTP_409_CONFLICT, error.message) from error
    if isinstance(error, RequestInvalid):
        raise HTTPException(422, error.message) from error
    raise error


def _status_filter(allowed: tuple[str, ...]):
    def check(status_: Annotated[str | None, Query(alias="status")] = None) -> str | None:
        if status_ is not None and status_ not in allowed:
            raise HTTPException(422, f"Statut inconnu. Valeurs : {', '.join(allowed)}.")
        return status_
    return Depends(check)


# --- Préinscriptions (SA-74) -------------------------------------------------------


@router.post("/preregistrations", response_model=PreregistrationOut, status_code=201)
def create_preregistration(payload: PreregistrationCreate, user: CandidateUser, db: DbSession):
    try:
        return preregistrations.create(db, user, payload)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/preregistrations", response_model=Page[PreregistrationOut])
def list_preregistrations(
    user: CurrentUser, db: DbSession,
    status_: Annotated[str | None, _status_filter(PREREGISTRATION_STATUSES)],
    page: PageNumber = 1, size: PageSize = 20,
):
    try:
        return preregistrations.list_for(db, user, status=status_, page=page, size=size)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/preregistrations/{preregistration_id}", response_model=PreregistrationOut)
def get_preregistration(preregistration_id: int, user: CurrentUser, db: DbSession):
    try:
        return preregistrations.get(db, user, preregistration_id)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/preregistrations/{preregistration_id}/submit", response_model=PreregistrationOut)
def submit_preregistration(preregistration_id: int, _: SubmitRequest, user: CandidateUser, db: DbSession):
    try:
        return preregistrations.submit(db, user, preregistration_id)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/preregistrations/{preregistration_id}/withdraw", response_model=PreregistrationOut)
def withdraw_preregistration(
    preregistration_id: int, user: CandidateUser, db: DbSession,
    reason: Annotated[str | None, Query(max_length=500)] = None,
):
    try:
        return preregistrations.withdraw(db, user, preregistration_id, reason)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/preregistrations/{preregistration_id}/transitions", response_model=PreregistrationOut)
def transition_preregistration(
    preregistration_id: int, payload: TransitionRequest, user: ResponsibleUser, db: DbSession
):
    try:
        return preregistrations.transition(db, user, preregistration_id, payload)
    except _ERRORS as exc:
        _raise(exc)


# --- Équivalences (SA-70, SA-71, SA-72) --------------------------------------------


@router.post("/equivalences", response_model=EquivalenceOut, status_code=201)
def create_equivalence(payload: EquivalenceCreate, user: CandidateUser, db: DbSession):
    try:
        return equivalences.create(db, user, payload)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/equivalences", response_model=Page[EquivalenceOut])
def list_equivalences(
    user: CurrentUser, db: DbSession,
    status_: Annotated[str | None, _status_filter(EQUIVALENCE_STATUSES)],
    page: PageNumber = 1, size: PageSize = 20,
):
    try:
        return equivalences.list_for(db, user, status=status_, page=page, size=size)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/equivalences/{request_id}", response_model=EquivalenceOut)
def get_equivalence(request_id: int, user: CurrentUser, db: DbSession):
    try:
        return equivalences.get(db, user, request_id)
    except _ERRORS as exc:
        _raise(exc)


@router.put("/equivalences/{request_id}/courses", response_model=EquivalenceOut)
def replace_equivalence_courses(
    request_id: int, payload: EquivalenceCoursesReplace, user: CandidateUser, db: DbSession
):
    try:
        return equivalences.replace_courses(db, user, request_id, payload.courses)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/equivalences/{request_id}/submit", response_model=EquivalenceOut)
def submit_equivalence(request_id: int, _: SubmitRequest, user: CandidateUser, db: DbSession):
    try:
        return equivalences.submit(db, user, request_id)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/equivalences/{request_id}/analysis", response_model=AnalysisOut)
def analyze_equivalence(request_id: int, payload: AnalysisRequest, user: CurrentUser, db: DbSession):
    try:
        return equivalences.analyze(db, user, request_id, payload.program_id)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/equivalences/{request_id}/analysis", response_model=AnalysisOut)
def get_equivalence_analysis(request_id: int, user: CurrentUser, db: DbSession):
    try:
        return equivalences.get_analysis(db, user, request_id)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/equivalences/{request_id}/transitions", response_model=EquivalenceOut)
def transition_equivalence(request_id: int, payload: TransitionRequest, user: ResponsibleUser, db: DbSession):
    try:
        return equivalences.transition(db, user, request_id, payload)
    except _ERRORS as exc:
        _raise(exc)


# --- Rendez-vous (SA-75) ---------------------------------------------------------


@router.post("/slots", response_model=SlotOut, status_code=201)
def create_slot(payload: SlotCreate, user: ResponsibleUser, db: DbSession):
    try:
        return appointments.create_slot(db, user, payload)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/slots", response_model=Page[SlotOut])
def list_slots(
    user: CurrentUser, db: DbSession,
    institution: Annotated[str | None, Query(max_length=20)] = None,
    page: PageNumber = 1, size: PageSize = 20,
):
    try:
        return appointments.list_slots(db, user, institution=institution, page=page, size=size)
    except _ERRORS as exc:
        _raise(exc)


@router.post("/appointments", response_model=AppointmentOut, status_code=201)
def book_appointment(payload: AppointmentCreate, user: CurrentUser, db: DbSession):
    try:
        return appointments.book(db, user, payload)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/appointments", response_model=Page[AppointmentOut])
def list_appointments(
    user: CurrentUser, db: DbSession,
    status_: Annotated[str | None, _status_filter(APPOINTMENT_STATUSES)],
    page: PageNumber = 1, size: PageSize = 20,
):
    try:
        return appointments.list_for(db, user, status=status_, page=page, size=size)
    except _ERRORS as exc:
        _raise(exc)


@router.get("/appointments/{appointment_id}", response_model=AppointmentOut)
def get_appointment(appointment_id: int, user: CurrentUser, db: DbSession):
    try:
        return appointments.get(db, user, appointment_id)
    except _ERRORS as exc:
        _raise(exc)


@router.patch("/appointments/{appointment_id}", response_model=AppointmentOut)
def act_on_appointment(appointment_id: int, payload: AppointmentAction, user: CurrentUser, db: DbSession):
    try:
        return appointments.act(db, user, appointment_id, payload)
    except _ERRORS as exc:
        _raise(exc)
