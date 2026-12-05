"""Appointment slots and bookings (SA-75).

Slots are opened by responsables with the ``entretien`` or ``administration``
permission on their institution. A candidate books a free slot (that booking
is the confirmation). A responsable may instead *propose* a slot to a
candidate, who then confirms it. Life cycle (model SA-13): PROPOSE → CONFIRME
→ REALISE, or ANNULE / ABSENT. A slot holds at most one active appointment.
"""

from __future__ import annotations

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.applications import (
    APPOINTMENT_ACTIVE,
    PREREGISTRATION_CLOSED,
    Appointment,
    AppointmentSlot,
    Preregistration,
)
from app.models.catalog import Institution
from app.models.identity import AppUser
from app.schemas.catalog import Page
from app.schemas.requests import (
    AppointmentAction,
    AppointmentCreate,
    AppointmentOut,
    HistoryEntryOut,
    SlotCreate,
    SlotOut,
)
from app.services.request_common import (
    READ_PERMISSIONS,
    RequestConflict,
    RequestForbidden,
    RequestInvalid,
    RequestNotFound,
    ensure_can_read,
    history_for,
    is_candidate,
    is_staff,
    now,
    paginate,
    record_history,
    require_staff,
    staff_institution_ids,
)

SLOT_PERMISSIONS = frozenset({"entretien", "administration"})


def _active_on_slot():
    return exists().where(
        Appointment.slot_id == AppointmentSlot.id, Appointment.status.in_(APPOINTMENT_ACTIVE)
    )


def _slot_out(slot: AppointmentSlot, institution: Institution, available: bool) -> SlotOut:
    return SlotOut(
        id=slot.id, institution_code=institution.code, staff_user_id=slot.staff_user_id,
        starts_at=slot.starts_at, ends_at=slot.ends_at, mode=slot.mode,
        is_open=slot.is_open, available=available,
    )


# --- créneaux ---------------------------------------------------------------------


def create_slot(db: Session, staff: AppUser, data: SlotCreate) -> SlotOut:
    institution = db.scalar(
        select(Institution).where(func.lower(Institution.code) == data.institution_code.lower())
    )
    if institution is None:
        raise RequestNotFound
    require_staff(db, staff, institution.id, SLOT_PERMISSIONS)
    if data.starts_at <= now():
        raise RequestInvalid("Un créneau doit commencer dans le futur.")
    slot = AppointmentSlot(
        institution_id=institution.id, staff_user_id=staff.id,
        starts_at=data.starts_at, ends_at=data.ends_at, mode=data.mode,
    )
    db.add(slot)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise RequestConflict("Vous avez déjà un créneau à cette heure.") from exc
    return _slot_out(slot, institution, True)


def list_slots(db: Session, user: AppUser, *, institution: str | None,
               page: int, size: int) -> Page[SlotOut]:
    """Candidates see free, open, future slots. Responsables see every future
    slot of their institutions, with its availability."""
    available = ~_active_on_slot()
    statement = (
        select(AppointmentSlot, Institution, available.label("available"))
        .join(Institution, Institution.id == AppointmentSlot.institution_id)
        .where(AppointmentSlot.starts_at > now())
        .order_by(AppointmentSlot.starts_at, AppointmentSlot.id)
    )
    if institution:
        statement = statement.where(func.lower(Institution.code) == institution.lower())
    if is_candidate(user):
        statement = statement.where(AppointmentSlot.is_open.is_(True), available)
    else:
        institutions = staff_institution_ids(db, user, READ_PERMISSIONS)
        if not institutions:
            raise RequestForbidden
        statement = statement.where(AppointmentSlot.institution_id.in_(institutions))
    total = db.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    rows = db.execute(statement.limit(size).offset((page - 1) * size)).all()
    return Page(items=[_slot_out(s, i, bool(a)) for s, i, a in rows], total=total, page=page, size=size)


# --- rendez-vous -----------------------------------------------------------------


def _load(db: Session, appointment_id: int) -> tuple[Appointment, AppointmentSlot, Institution]:
    row = db.execute(
        select(Appointment, AppointmentSlot, Institution)
        .join(AppointmentSlot, AppointmentSlot.id == Appointment.slot_id)
        .join(Institution, Institution.id == AppointmentSlot.institution_id)
        .where(Appointment.id == appointment_id)
    ).first()
    if row is None:
        raise RequestNotFound
    return row[0], row[1], row[2]


def _out(db: Session, item: Appointment, slot: AppointmentSlot, institution: Institution,
         *, with_history: bool = True) -> AppointmentOut:
    return AppointmentOut(
        id=item.id, candidate_id=item.candidate_id, preregistration_id=item.preregistration_id,
        slot=_slot_out(slot, institution, item.status not in APPOINTMENT_ACTIVE),
        status=item.status, confirmed_at=item.confirmed_at, cancelled_at=item.cancelled_at,
        cancel_reason=item.cancel_reason, created_at=item.created_at,
        history=[HistoryEntryOut.model_validate(h) for h in history_for(db, appointment_id=item.id)]
        if with_history else [],
    )


def book(db: Session, user: AppUser, data: AppointmentCreate) -> AppointmentOut:
    slot = db.scalar(select(AppointmentSlot).where(AppointmentSlot.id == data.slot_id).with_for_update())
    if slot is None:
        raise RequestNotFound
    institution = db.get(Institution, slot.institution_id)

    if is_candidate(user):
        if data.candidate_id not in (None, user.id):
            raise RequestInvalid("Un candidat ne réserve que pour lui-même.")
        candidate_id, status = user.id, "CONFIRME"
    elif is_staff(user):
        require_staff(db, user, institution.id, SLOT_PERMISSIONS)
        if data.candidate_id is None:
            raise RequestInvalid("Indiquez le candidat à qui proposer ce créneau.")
        candidate = db.get(AppUser, data.candidate_id)
        if candidate is None or not is_candidate(candidate):
            raise RequestNotFound
        candidate_id, status = candidate.id, "PROPOSE"
    else:
        raise RequestForbidden

    if not slot.is_open or slot.starts_at <= now():
        raise RequestConflict("Ce créneau n'est plus disponible.")
    if data.preregistration_id is not None:
        prereg = db.get(Preregistration, data.preregistration_id)
        if prereg is None or prereg.candidate_id != candidate_id:
            raise RequestNotFound
        if prereg.status in (*PREREGISTRATION_CLOSED, "BROUILLON"):
            raise RequestConflict("La préinscription doit être soumise et encore ouverte.")
    taken = db.scalar(
        select(Appointment.id).where(Appointment.slot_id == slot.id,
                                     Appointment.status.in_(APPOINTMENT_ACTIVE))
    )
    if taken is not None:
        raise RequestConflict("Ce créneau est déjà pris.")

    moment = now()
    item = Appointment(
        candidate_id=candidate_id, preregistration_id=data.preregistration_id, slot_id=slot.id,
        status=status, confirmed_at=moment if status == "CONFIRME" else None,
    )
    db.add(item)
    try:
        db.flush()
    except IntegrityError as exc:  # concurrent booking of the same slot
        db.rollback()
        raise RequestConflict("Ce créneau est déjà pris.") from exc
    record_history(db, from_status=None, to_status=status, actor=user, appointment_id=item.id)
    db.commit()
    return _out(db, item, slot, institution)


def get(db: Session, user: AppUser, appointment_id: int) -> AppointmentOut:
    item, slot, institution = _load(db, appointment_id)
    ensure_can_read(db, user, candidate_id=item.candidate_id, institution_id=institution.id)
    return _out(db, item, slot, institution)


def list_for(db: Session, user: AppUser, *, status: str | None, page: int, size: int) -> Page[AppointmentOut]:
    statement = (
        select(Appointment)
        .join(AppointmentSlot, AppointmentSlot.id == Appointment.slot_id)
        .order_by(AppointmentSlot.starts_at, Appointment.id)
    )
    if is_candidate(user):
        statement = statement.where(Appointment.candidate_id == user.id)
    else:
        institutions = staff_institution_ids(db, user, READ_PERMISSIONS)
        if not institutions:
            raise RequestForbidden
        statement = statement.where(AppointmentSlot.institution_id.in_(institutions))
    if status:
        statement = statement.where(Appointment.status == status)
    rows, total = paginate(db, statement, page, size)
    return Page(items=[_out(db, *_load(db, r.id), with_history=False) for r in rows],
                total=total, page=page, size=size)


def act(db: Session, user: AppUser, appointment_id: int, data: AppointmentAction) -> AppointmentOut:
    item, slot, institution = _load(db, appointment_id)
    candidate_side = is_candidate(user)
    if candidate_side:
        if item.candidate_id != user.id:
            raise RequestNotFound
        if data.action not in ("confirm", "cancel"):
            raise RequestForbidden
    else:
        require_staff(db, user, institution.id, SLOT_PERMISSIONS)
        if data.action == "confirm":
            raise RequestForbidden  # only the candidate confirms a proposal

    previous = item.status
    moment = now()
    if data.action == "confirm":
        if previous != "PROPOSE":
            raise RequestConflict("Seul un rendez-vous proposé peut être confirmé.")
        item.status, item.confirmed_at = "CONFIRME", moment
    elif data.action == "cancel":
        if previous not in APPOINTMENT_ACTIVE:
            raise RequestConflict("Ce rendez-vous n'est plus actif.")
        item.status, item.cancelled_at, item.cancel_reason = "ANNULE", moment, data.reason
    else:  # done / absent, staff only, after confirmation
        if previous != "CONFIRME":
            raise RequestConflict("Le rendez-vous doit être confirmé.")
        item.status = "REALISE" if data.action == "done" else "ABSENT"

    record_history(db, from_status=previous, to_status=item.status, actor=user,
                   reason=data.reason, appointment_id=item.id)
    db.commit()
    return _out(db, item, slot, institution)
