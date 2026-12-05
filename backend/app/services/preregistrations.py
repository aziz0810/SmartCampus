"""Pre-registration service (SA-74).

Life cycle (model SA-13): BROUILLON → SOUMISE → QCM_EN_ATTENTE → QCM_TERMINE
→ ENTRETIEN → ADMISE / REFUSEE; ADMISE → INSCRITE; ABANDONNEE from any open
state (candidate withdrawal). Only a responsable moves a file after submission.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.applications import PREREGISTRATION_CLOSED, Preregistration
from app.models.catalog import Formation, Institution, Specialty
from app.models.identity import AppUser
from app.schemas.catalog import Page
from app.schemas.requests import (
    HistoryEntryOut,
    PreregistrationCreate,
    PreregistrationOut,
    TransitionRequest,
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
    now,
    paginate,
    record_history,
    require_staff,
    staff_institution_ids,
)

DECISION_PERMISSIONS = frozenset({"academique", "entretien", "administration"})

# Staff-driven transitions after submission.
STAFF_TRANSITIONS: dict[str, frozenset[str]] = {
    "SOUMISE": frozenset({"QCM_EN_ATTENTE", "ENTRETIEN", "REFUSEE"}),
    "QCM_EN_ATTENTE": frozenset({"QCM_TERMINE", "REFUSEE"}),
    "QCM_TERMINE": frozenset({"ENTRETIEN", "REFUSEE"}),
    "ENTRETIEN": frozenset({"ADMISE", "REFUSEE"}),
    "ADMISE": frozenset({"INSCRITE"}),
}
DECISIONS = frozenset({"ADMISE", "REFUSEE", "INSCRITE"})
FINAL = frozenset({*PREREGISTRATION_CLOSED, "INSCRITE"})


def _load(db: Session, preregistration_id: int) -> tuple[Preregistration, Formation, Institution]:
    row = db.execute(
        select(Preregistration, Formation, Institution)
        .join(Formation, Formation.id == Preregistration.formation_id)
        .join(Institution, Institution.id == Formation.institution_id)
        .where(Preregistration.id == preregistration_id)
    ).first()
    if row is None:
        raise RequestNotFound
    return row[0], row[1], row[2]


def _out(
    db: Session,
    item: Preregistration,
    formation: Formation,
    institution: Institution,
    *,
    with_history: bool = False,
) -> PreregistrationOut:
    history = (
        [HistoryEntryOut.model_validate(h) for h in history_for(db, preregistration_id=item.id)]
        if with_history
        else []
    )
    return PreregistrationOut(
        id=item.id,
        candidate_id=item.candidate_id,
        formation_id=formation.id,
        formation_name=formation.name,
        institution_code=institution.code,
        specialty_id=item.specialty_id,
        academic_year=item.academic_year,
        status=item.status,
        consent_at=item.consent_at,
        submitted_at=item.submitted_at,
        decided_at=item.decided_at,
        decision_reason=item.decision_reason,
        created_at=item.created_at,
        history=history,
    )


def create(db: Session, candidate: AppUser, data: PreregistrationCreate) -> PreregistrationOut:
    formation = db.get(Formation, data.formation_id)
    if formation is None:
        raise RequestNotFound
    if data.specialty_id is not None:
        specialty = db.get(Specialty, data.specialty_id)
        if specialty is None or specialty.formation_id != formation.id:
            raise RequestInvalid("La spécialité n'appartient pas à cette formation.")

    item = Preregistration(
        candidate_id=candidate.id,
        formation_id=formation.id,
        specialty_id=data.specialty_id,
        academic_year=data.academic_year,
        status="BROUILLON",
    )
    db.add(item)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise RequestConflict("Une préinscription active existe déjà pour cette formation.") from exc
    record_history(db, from_status=None, to_status="BROUILLON", actor=candidate,
                   preregistration_id=item.id)
    db.commit()
    return get(db, candidate, item.id)


def get(db: Session, user: AppUser, preregistration_id: int) -> PreregistrationOut:
    item, formation, institution = _load(db, preregistration_id)
    ensure_can_read(db, user, candidate_id=item.candidate_id, institution_id=institution.id)
    return _out(db, item, formation, institution, with_history=True)


def list_for(
    db: Session, user: AppUser, *, status: str | None, page: int, size: int
) -> Page[PreregistrationOut]:
    statement = (
        select(Preregistration)
        .join(Formation, Formation.id == Preregistration.formation_id)
        .order_by(Preregistration.created_at.desc(), Preregistration.id.desc())
    )
    if is_candidate(user):
        statement = statement.where(Preregistration.candidate_id == user.id)
    else:
        institutions = staff_institution_ids(db, user, READ_PERMISSIONS)
        if not institutions:
            raise RequestForbidden
        statement = statement.where(Formation.institution_id.in_(institutions))
    if status:
        statement = statement.where(Preregistration.status == status)
    rows, total = paginate(db, statement, page, size)
    items = [_out(db, *_load(db, r.id)) for r in rows]
    return Page(items=items, total=total, page=page, size=size)


def _own_for_update(db: Session, candidate: AppUser, preregistration_id: int) -> Preregistration:
    item = db.scalar(
        select(Preregistration).where(Preregistration.id == preregistration_id).with_for_update()
    )
    if item is None or item.candidate_id != candidate.id:
        raise RequestNotFound
    return item


def submit(db: Session, candidate: AppUser, preregistration_id: int) -> PreregistrationOut:
    item = _own_for_update(db, candidate, preregistration_id)
    if item.status != "BROUILLON":
        raise RequestConflict("Seul un brouillon peut être soumis.")
    moment = now()
    item.consent_at = moment
    item.submitted_at = moment
    item.status = "SOUMISE"
    record_history(db, from_status="BROUILLON", to_status="SOUMISE", actor=candidate,
                   reason="Soumission avec consentement", preregistration_id=item.id)
    db.commit()
    return get(db, candidate, item.id)


def withdraw(
    db: Session, candidate: AppUser, preregistration_id: int, reason: str | None
) -> PreregistrationOut:
    item = _own_for_update(db, candidate, preregistration_id)
    if item.status in FINAL:
        raise RequestConflict("Ce dossier est déjà clôturé.")
    previous = item.status
    item.status = "ABANDONNEE"
    record_history(db, from_status=previous, to_status="ABANDONNEE", actor=candidate,
                   reason=reason, preregistration_id=item.id)
    db.commit()
    return get(db, candidate, item.id)


def transition(
    db: Session, staff: AppUser, preregistration_id: int, data: TransitionRequest
) -> PreregistrationOut:
    item, formation, institution = _load(db, preregistration_id)
    require_staff(db, staff, institution.id, DECISION_PERMISSIONS)
    allowed = STAFF_TRANSITIONS.get(item.status, frozenset())
    if data.to_status not in allowed:
        raise RequestConflict(
            f"Passage {item.status} → {data.to_status} impossible."
        )
    if data.to_status == "REFUSEE" and not data.reason:
        raise RequestInvalid("Un refus doit être motivé.")

    previous = item.status
    item.status = data.to_status
    if data.to_status in DECISIONS and item.decided_at is None:
        item.decided_at = now()
    if data.to_status in {"ADMISE", "REFUSEE"}:
        item.decision_reason = data.reason
    record_history(db, from_status=previous, to_status=data.to_status, actor=staff,
                   reason=data.reason, preregistration_id=item.id)
    db.commit()
    return _out(db, item, formation, institution, with_history=True)
