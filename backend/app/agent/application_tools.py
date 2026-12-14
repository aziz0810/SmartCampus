"""SA-76: let the agent accompany pre-registration, appointments and equivalences.

The tools reuse the request services (SA-70/71/72/74/75), so the agent obeys
exactly the same rules as the API: a candidate only ever acts on their own
files, states must allow the action, and history is recorded. Every action
that changes a file is ``mutating`` and therefore goes through the agent's
explicit confirmation step: nothing is submitted, booked or cancelled before
the candidate approves the summary shown to them.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.registry import AgentActorContext, AgentToolSpec, ToolRegistry
from app.models.applications import (
    EQUIVALENCE_DECIDED,
    Appointment,
    AppointmentSlot,
    EquivalenceRequest,
    Preregistration,
)
from app.models.catalog import Formation, Institution, Program, Specialty
from app.models.equivalence import EquivalenceCourse
from app.schemas.requests import AppointmentAction, AppointmentCreate
from app.services import appointments, equivalences, preregistrations
from app.services.request_common import (
    RequestConflict,
    RequestForbidden,
    RequestInvalid,
    RequestNotFound,
)

CANDIDATE = frozenset({"candidat"})


# --- arguments --------------------------------------------------------------------


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SlotsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: str | None = Field(default=None, max_length=20, description="Code de l'établissement, ex. IIT")


class BookArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot_id: int = Field(ge=1, description="ID du créneau choisi (voir list_available_slots)")
    preregistration_id: int | None = Field(default=None, ge=1, description="Préinscription liée, optionnelle")


class AppointmentIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    appointment_id: int = Field(ge=1, description="ID du rendez-vous")
    reason: str | None = Field(default=None, max_length=500, description="Motif, optionnel")


class PreregistrationIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preregistration_id: int = Field(ge=1, description="ID de la préinscription")
    reason: str | None = Field(default=None, max_length=500, description="Motif d'abandon, optionnel")


class EquivalenceIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: int = Field(ge=1, description="ID de la demande d'équivalence")


class PreanalysisArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: int = Field(ge=1, description="ID de la demande d'équivalence")
    program_id: int | None = Field(
        default=None, ge=1,
        description="Programme visé ; si absent, le programme le plus récent de la formation est utilisé",
    )


# --- helpers ----------------------------------------------------------------------


def _safe(action: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Turn service errors into a result the agent can explain to the candidate."""
    try:
        return {"ok": True, **action()}
    except RequestNotFound:
        return {"ok": False, "error": "Élément introuvable parmi vos dossiers."}
    except RequestForbidden:
        return {"ok": False, "error": "Cette action n'est pas autorisée pour vous."}
    except (RequestConflict, RequestInvalid) as exc:
        return {"ok": False, "error": exc.message}


def _appointment_view(a) -> dict[str, Any]:
    return {
        "id": a.id,
        "status": a.status,
        "starts_at": a.slot.starts_at.isoformat(),
        "institution": a.slot.institution_code,
        "mode": a.slot.mode,
        "preregistration_id": a.preregistration_id,
    }


# --- read-only tools --------------------------------------------------------------


def _my_applications(db: Session, actor: AgentActorContext, _args: NoArgs) -> dict[str, Any]:
    user = actor.user
    prereg = preregistrations.list_for(db, user, status=None, page=1, size=20).items
    equiv = equivalences.list_for(db, user, status=None, page=1, size=20).items
    appts = appointments.list_for(db, user, status=None, page=1, size=20).items
    analyses = {}
    for e in equiv:
        try:
            report = equivalences.get_analysis(db, user, e.id)
            analyses[e.id] = {"coverage": float(report.coverage), "suggested_decision": report.suggested_decision}
        except RequestNotFound:
            pass
    return {
        "ok": True,
        "preregistrations": [
            {"id": p.id, "formation": p.formation_name, "institution": p.institution_code,
             "status": p.status, "academic_year": p.academic_year}
            for p in prereg
        ],
        "equivalences": [
            {"id": e.id, "formation": e.target_formation_name, "entry_year": e.target_entry_year,
             "status": e.status, "pre_analysis": analyses.get(e.id)}
            for e in equiv
        ],
        "appointments": [_appointment_view(a) for a in appts],
        "note": "Les propositions d'équivalence ne sont pas des décisions : un responsable décide.",
    }


def _available_slots(db: Session, actor: AgentActorContext, args: SlotsArgs) -> dict[str, Any]:
    page = appointments.list_slots(db, actor.user, institution=args.institution, page=1, size=10)
    return {
        "ok": True,
        "slots": [
            {"slot_id": s.id, "starts_at": s.starts_at.isoformat(), "ends_at": s.ends_at.isoformat(),
             "institution": s.institution_code, "mode": s.mode}
            for s in page.items
        ],
        "total": page.total,
    }


def _default_program_id(db: Session, formation_id: int) -> int | None:
    return db.scalar(
        select(Program.id)
        .join(Specialty, Specialty.id == Program.specialty_id)
        .where(Specialty.formation_id == formation_id)
        .order_by(Program.academic_year.desc(), Program.id)
        .limit(1)
    )


def _preanalysis(db: Session, actor: AgentActorContext, args: PreanalysisArgs) -> dict[str, Any]:
    def run() -> dict[str, Any]:
        request = equivalences.get(db, actor.user, args.request_id)
        if request.status in EQUIVALENCE_DECIDED:
            raise RequestConflict("Cette demande est déjà décidée par un responsable.")
        program_id = args.program_id or _default_program_id(db, request.target_formation_id)
        if program_id is None:
            raise RequestInvalid("Aucun programme n'est publié pour cette formation.")
        report = equivalences.analyze(db, actor.user, args.request_id, program_id)
        return {
            "coverage": float(report.coverage),
            "suggested_decision": report.suggested_decision,
            "human_decision_required": True,
            "summary": report.summary,
            "subjects": [
                {"subject": d.subject_name, "status": d.status, "reasons": d.reasons} for d in report.details
            ],
        }
    return _safe(run)


# --- actions (mutating: explicit confirmation required) ----------------------------


def _book(db: Session, actor: AgentActorContext, args: BookArgs) -> dict[str, Any]:
    payload = AppointmentCreate(slot_id=args.slot_id, preregistration_id=args.preregistration_id)
    return _safe(lambda: {"appointment": _appointment_view(appointments.book(db, actor.user, payload))})


def _appointment_action(action: str):
    def handler(db: Session, actor: AgentActorContext, args: AppointmentIdArgs) -> dict[str, Any]:
        payload = AppointmentAction(action=action, reason=args.reason)
        return _safe(lambda: {"appointment": _appointment_view(
            appointments.act(db, actor.user, args.appointment_id, payload))})
    return handler


def _submit_preregistration(db: Session, actor: AgentActorContext, args: PreregistrationIdArgs) -> dict[str, Any]:
    def run() -> dict[str, Any]:
        out = preregistrations.submit(db, actor.user, args.preregistration_id)
        return {"preregistration": {"id": out.id, "status": out.status, "consent_at": out.consent_at.isoformat()}}
    return _safe(run)


def _withdraw_preregistration(db: Session, actor: AgentActorContext, args: PreregistrationIdArgs) -> dict[str, Any]:
    def run() -> dict[str, Any]:
        out = preregistrations.withdraw(db, actor.user, args.preregistration_id, args.reason)
        return {"preregistration": {"id": out.id, "status": out.status}}
    return _safe(run)


def _submit_equivalence(db: Session, actor: AgentActorContext, args: EquivalenceIdArgs) -> dict[str, Any]:
    def run() -> dict[str, Any]:
        out = equivalences.submit(db, actor.user, args.request_id)
        return {"equivalence": {"id": out.id, "status": out.status}}
    return _safe(run)


# --- readable recaps shown before confirmation (SA-76) --------------------------------
# Only the caller's own records are described; otherwise the generic text is kept.

TUNIS = timezone(timedelta(hours=1))  # Tunisia: UTC+1, no daylight saving time
_DAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
_MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
           "septembre", "octobre", "novembre", "décembre")


def _when(moment: datetime) -> str:
    local = moment.astimezone(TUNIS)
    return f"{_DAYS[local.weekday()]} {local.day} {_MONTHS[local.month - 1]} à {local:%H:%M} (heure de Tunis)"


def _formation_label(db: Session, formation_id: int) -> str:
    row = db.execute(
        select(Formation.name, Institution.code)
        .join(Institution, Institution.id == Formation.institution_id)
        .where(Formation.id == formation_id)
    ).first()
    return f"« {row[0]} » ({row[1]})" if row else f"formation n°{formation_id}"


def _own_prereg(db: Session, actor: AgentActorContext, prereg_id: int | None) -> Preregistration | None:
    if prereg_id is None:
        return None
    prereg = db.get(Preregistration, prereg_id)
    return prereg if prereg is not None and prereg.candidate_id == actor.user.id else None


def _slot_text(db: Session, slot: AppointmentSlot) -> str:
    institution = db.get(Institution, slot.institution_id)
    mode = "en visio" if slot.mode == "visio" else "en présentiel"
    return f"entretien {mode} à l'{institution.code if institution else 'établissement'}, le {_when(slot.starts_at)}"


def _recap_book(db: Session, actor: AgentActorContext, args: BookArgs) -> str:
    slot = db.get(AppointmentSlot, args.slot_id)
    if slot is None:
        return ""
    text = f"Réserver : {_slot_text(db, slot)}"
    prereg = _own_prereg(db, actor, args.preregistration_id)
    if prereg is not None:
        text += f", pour votre préinscription en {_formation_label(db, prereg.formation_id)}"
    return text + ". Le rendez-vous sera confirmé dès votre accord."


def _recap_appointment(verb: str):
    def build(db: Session, actor: AgentActorContext, args: AppointmentIdArgs) -> str:
        appointment = db.get(Appointment, args.appointment_id)
        if appointment is None or appointment.candidate_id != actor.user.id:
            return ""
        slot = db.get(AppointmentSlot, appointment.slot_id)
        reason = f" Motif : {args.reason}." if args.reason else ""
        return f"{verb} votre rendez-vous : {_slot_text(db, slot)}.{reason}"
    return build


def _recap_submit_prereg(db: Session, actor: AgentActorContext, args: PreregistrationIdArgs) -> str:
    prereg = _own_prereg(db, actor, args.preregistration_id)
    if prereg is None:
        return ""
    year = f", année {prereg.academic_year}" if prereg.academic_year else ""
    return (f"Soumettre votre préinscription en {_formation_label(db, prereg.formation_id)}{year}. "
            "En confirmant, vous consentez au traitement de votre dossier par l'établissement ; "
            "il ne sera plus modifiable.")


def _recap_withdraw_prereg(db: Session, actor: AgentActorContext, args: PreregistrationIdArgs) -> str:
    prereg = _own_prereg(db, actor, args.preregistration_id)
    if prereg is None:
        return ""
    return (f"Abandonner votre préinscription en {_formation_label(db, prereg.formation_id)} "
            f"(statut actuel : {prereg.status}). Cette décision est définitive pour ce dossier.")


def _recap_submit_equivalence(db: Session, actor: AgentActorContext, args: EquivalenceIdArgs) -> str:
    request = db.get(EquivalenceRequest, args.request_id)
    if request is None or request.candidate_id != actor.user.id:
        return ""
    courses = db.scalar(select(func.count()).select_from(EquivalenceCourse)
                        .where(EquivalenceCourse.equivalence_request_id == request.id)) or 0
    return (f"Soumettre votre demande d'équivalence pour {_formation_label(db, request.target_formation_id)}, "
            f"entrée en année {request.target_entry_year}, avec {courses} cours déclaré(s). "
            "En confirmant, vous consentez à son examen par l'établissement.")


# --- registration -----------------------------------------------------------------------


def register_application_tools(registry: ToolRegistry) -> None:
    specs = [
        AgentToolSpec(
            name="get_my_applications",
            description="Voir l'état de mes préinscriptions, demandes d'équivalence (avec pré-analyse) et rendez-vous.",
            args_schema=NoArgs, handler=_my_applications, allowed_actors=CANDIDATE,
        ),
        AgentToolSpec(
            name="list_available_slots",
            description="Lister les créneaux d'entretien libres, éventuellement pour un établissement (IIT, ISB).",
            args_schema=SlotsArgs, handler=_available_slots, allowed_actors=CANDIDATE,
        ),
        AgentToolSpec(
            name="run_equivalence_preanalysis",
            description="Calculer la pré-analyse d'une demande d'équivalence du candidat (matières validées, couverture). "
                        "Le résultat est une proposition, jamais une décision.",
            args_schema=PreanalysisArgs, handler=_preanalysis, allowed_actors=CANDIDATE,
        ),
        AgentToolSpec(
            name="book_appointment",
            description="Réserver un créneau d'entretien libre, éventuellement lié à une préinscription soumise. Nécessite confirmation.",
            args_schema=BookArgs, handler=_book, allowed_actors=CANDIDATE, mutating=True,
            context_summary_builder=_recap_book,
            summary_builder=lambda a: f"Réserver le créneau n°{a.slot_id}"
            + (f" pour la préinscription n°{a.preregistration_id}." if a.preregistration_id else "."),
        ),
        AgentToolSpec(
            name="confirm_proposed_appointment",
            description="Confirmer un rendez-vous proposé par un responsable. Nécessite confirmation.",
            args_schema=AppointmentIdArgs, handler=_appointment_action("confirm"),
            allowed_actors=CANDIDATE, mutating=True,
            summary_builder=lambda a: f"Confirmer le rendez-vous n°{a.appointment_id}.",
            context_summary_builder=_recap_appointment("Confirmer"),
        ),
        AgentToolSpec(
            name="cancel_appointment",
            description="Annuler un de mes rendez-vous actifs. Nécessite confirmation.",
            args_schema=AppointmentIdArgs, handler=_appointment_action("cancel"),
            allowed_actors=CANDIDATE, mutating=True,
            summary_builder=lambda a: f"Annuler le rendez-vous n°{a.appointment_id}.",
            context_summary_builder=_recap_appointment("Annuler"),
        ),
        AgentToolSpec(
            name="submit_preregistration",
            description="Soumettre un brouillon de préinscription. La confirmation vaut consentement explicite du candidat.",
            args_schema=PreregistrationIdArgs, handler=_submit_preregistration,
            allowed_actors=CANDIDATE, mutating=True, context_summary_builder=_recap_submit_prereg,
            summary_builder=lambda a: (
                f"Soumettre la préinscription n°{a.preregistration_id}. En confirmant, vous consentez "
                "au traitement de votre dossier par l'établissement."
            ),
        ),
        AgentToolSpec(
            name="withdraw_preregistration",
            description="Abandonner une de mes préinscriptions encore ouvertes. Nécessite confirmation.",
            args_schema=PreregistrationIdArgs, handler=_withdraw_preregistration,
            allowed_actors=CANDIDATE, mutating=True, context_summary_builder=_recap_withdraw_prereg,
            summary_builder=lambda a: f"Abandonner la préinscription n°{a.preregistration_id} (irréversible pour ce dossier).",
        ),
        AgentToolSpec(
            name="submit_equivalence_request",
            description="Soumettre une demande d'équivalence (brouillon ou dossier incomplet complété). "
                        "La confirmation vaut consentement explicite du candidat.",
            args_schema=EquivalenceIdArgs, handler=_submit_equivalence,
            allowed_actors=CANDIDATE, mutating=True, context_summary_builder=_recap_submit_equivalence,
            summary_builder=lambda a: (
                f"Soumettre la demande d'équivalence n°{a.request_id}. En confirmant, vous consentez "
                "à son examen par l'établissement."
            ),
        ),
    ]
    for spec in specs:
        registry.register(spec)
