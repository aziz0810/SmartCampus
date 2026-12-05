"""Candidate and staff business tools (read-only and explicit-confirmation mutating tools)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.registry import AgentActorContext, AgentToolSpec, ToolRegistry
from app.auth.roles import CANDIDATE_ROLE_CODES
from app.models.applications import (
    CandidateProfile,
    Preregistration,
    RequestStatusHistory,
)
from app.models.catalog import Formation, Institution, Specialty
from app.models.identity import AppUser, Role
from app.schemas.catalog import ACADEMIC_YEAR_PATTERN
from app.services import catalog as catalog_service
from app.services.conversations import ensure_candidate_profile


class EmptyCandidateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UpdateCandidateProfileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_level: str | None = Field(
        default=None, max_length=255, description="Niveau scolaire ou universitaire actuel"
    )
    career_goal: str | None = Field(
        default=None, max_length=1000, description="Objectif professionnel visé"
    )
    preferred_language: str | None = Field(
        default=None, max_length=20, description="Langue préférée (fr, ar-tn, arabizi)"
    )
    interests: list[str] | None = Field(
        default=None, description="Centres d'intérêt académiques"
    )
    favorite_subjects: list[str] | None = Field(
        default=None, description="Matières préférées"
    )


class CreatePreregistrationDraftArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    formation_id: int | None = Field(default=None, ge=1, description="ID de la formation")
    formation_query: str | None = Field(
        default=None, max_length=100, description="Nom ou code de la formation souhaitée"
    )
    specialty_id: int | None = Field(default=None, ge=1, description="ID de spécialité optionnel")
    academic_year: str | None = Field(
        default=None, pattern=ACADEMIC_YEAR_PATTERN, description="Année universitaire YYYY-YYYY"
    )


def _handle_get_my_profile(
    db: Session, actor: AgentActorContext, _args: EmptyCandidateArgs
) -> dict[str, Any]:
    assert actor.user is not None
    profile = ensure_candidate_profile(db, actor.user.id)
    preregistrations = db.execute(
        select(Preregistration, Formation.name)
        .join(Formation, Formation.id == Preregistration.formation_id)
        .where(Preregistration.candidate_id == actor.user.id)
        .order_by(Preregistration.created_at.desc())
    ).all()
    db.commit()
    return {
        "found": True,
        "profile": {
            "academic_level": profile.academic_level,
            "career_goal": profile.career_goal,
            "preferred_language": profile.preferred_language,
            "favorite_subjects": profile.favorite_subjects,
            "interests": profile.interests,
        },
        "preregistrations": [
            {
                "id": p.id,
                "formation_id": p.formation_id,
                "formation_name": fname,
                "academic_year": p.academic_year,
                "status": p.status,
            }
            for p, fname in preregistrations
        ],
    }


def _handle_update_profile(
    db: Session, actor: AgentActorContext, args: UpdateCandidateProfileArgs
) -> dict[str, Any]:
    assert actor.user is not None
    profile = ensure_candidate_profile(db, actor.user.id)
    updates = args.model_dump(exclude_unset=True, exclude_none=True)
    for field, value in updates.items():
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return {
        "updated": True,
        "updated_fields": sorted(updates.keys()),
        "profile": {
            "academic_level": profile.academic_level,
            "career_goal": profile.career_goal,
            "preferred_language": profile.preferred_language,
            "favorite_subjects": profile.favorite_subjects,
            "interests": profile.interests,
        },
    }


def _resolve_target_formation(
    db: Session, args: CreatePreregistrationDraftArgs
) -> tuple[Formation | None, str | None]:
    if args.formation_id is not None:
        formation = db.get(Formation, args.formation_id)
        if formation is None:
            return None, "Formation introuvable dans le catalogue."
        return formation, None

    if args.formation_query:
        page = catalog_service.list_formations(
            db, institution=None, kind=None, q=args.formation_query, page=1, size=5
        )
        if not page.items:
            return None, f"Aucune formation trouvée pour « {args.formation_query} »."
        needle = args.formation_query.strip().casefold()
        exact = [
            item
            for item in page.items
            if item.code.casefold() == needle or item.name.casefold() == needle
        ]
        chosen_id = exact[0].id if exact else (page.items[0].id if len(page.items) == 1 else None)
        if chosen_id is None:
            names = ", ".join(item.name for item in page.items)
            return None, f"Plusieurs formations correspondent ({names}). Veuillez préciser."
        return db.get(Formation, chosen_id), None

    return None, "Veuillez indiquer la formation souhaitée (formation_id ou formation_query)."


def _handle_create_preregistration_draft(
    db: Session, actor: AgentActorContext, args: CreatePreregistrationDraftArgs
) -> dict[str, Any]:
    assert actor.user is not None
    formation, err = _resolve_target_formation(db, args)
    if formation is None:
        return {"created": False, "error": err}

    if args.specialty_id is not None:
        spec = db.get(Specialty, args.specialty_id)
        if spec is None or spec.formation_id != formation.id:
            return {"created": False, "error": "Spécialité invalide pour cette formation."}

    existing_active = db.scalar(
        select(Preregistration).where(
            Preregistration.candidate_id == actor.user.id,
            Preregistration.formation_id == formation.id,
            Preregistration.status.notin_(("REFUSEE", "ABANDONNEE")),
        )
    )
    if existing_active is not None:
        return {
            "created": False,
            "error": (
                f"Une préinscription active existe déjà pour « {formation.name} » "
                f"(statut : {existing_active.status})."
            ),
        }

    ensure_candidate_profile(db, actor.user.id)
    prereg = Preregistration(
        candidate_id=actor.user.id,
        formation_id=formation.id,
        specialty_id=args.specialty_id,
        academic_year=args.academic_year or "2026-2027",
        status="BROUILLON",
        is_demo=formation.is_demo,
        source_note="Brouillon initié via l'assistant après confirmation explicite du candidat.",
    )
    db.add(prereg)
    db.flush()
    db.add(
        RequestStatusHistory(
            preregistration_id=prereg.id,
            from_status=None,
            to_status="BROUILLON",
            actor_id=actor.user.id,
            reason="Création de brouillon via assistant (confirmation explicite).",
            changed_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    db.refresh(prereg)

    inst = db.get(Institution, formation.institution_id)
    return {
        "created": True,
        "preregistration": {
            "id": prereg.id,
            "formation_id": formation.id,
            "formation_name": formation.name,
            "institution": inst.code if inst else None,
            "academic_year": prereg.academic_year,
            "status": prereg.status,
        },
    }


def _summarize_profile_update(args: UpdateCandidateProfileArgs) -> str:
    fields = args.model_dump(exclude_unset=True, exclude_none=True)
    if not fields:
        return "Mettre à jour votre profil candidat."
    parts = [f"{k}={v}" for k, v in fields.items()]
    return f"Mettre à jour votre profil candidat ({', '.join(parts)})."


def _summarize_preregistration(args: CreatePreregistrationDraftArgs) -> str:
    target = args.formation_query or f"formation #{args.formation_id}"
    year = args.academic_year or "2026-2027"
    return (
        f"Créer un brouillon de préinscription pour « {target} » "
        f"(année {year})."
    )


def _handle_list_candidates_overview(
    db: Session, _actor: AgentActorContext, _args: EmptyCandidateArgs
) -> dict[str, Any]:
    rows = db.execute(
        select(AppUser, CandidateProfile, func.count(Preregistration.id))
        .join(Role, Role.id == AppUser.role_id)
        .outerjoin(CandidateProfile, CandidateProfile.user_id == AppUser.id)
        .outerjoin(Preregistration, Preregistration.candidate_id == AppUser.id)
        .where(func.lower(Role.code).in_(CANDIDATE_ROLE_CODES))
        .group_by(AppUser.id, CandidateProfile.id)
        .order_by(AppUser.id.desc())
        .limit(20)
    ).all()
    return {
        "found": bool(rows),
        "count": len(rows),
        "candidates": [
            {
                "id": u.id,
                "full_name": u.full_name,
                "academic_level": p.academic_level if p else None,
                "preregistration_count": int(cnt),
            }
            for u, p, cnt in rows
        ],
    }


def register_business_tools(registry: ToolRegistry) -> None:
    registry.register(
        AgentToolSpec(
            name="get_my_candidate_profile",
            description="Consulter le profil académique et les préinscriptions du candidat connecté.",
            args_schema=EmptyCandidateArgs,
            handler=_handle_get_my_profile,
            allowed_actors=frozenset({"candidat"}),
            mutating=False,
        )
    )
    registry.register(
        AgentToolSpec(
            name="update_candidate_profile",
            description="Mettre à jour le profil académique du candidat (niveau, objectif, langue, intérêts). Nécessite confirmation.",
            args_schema=UpdateCandidateProfileArgs,
            handler=_handle_update_profile,
            allowed_actors=frozenset({"candidat"}),
            mutating=True,
            summary_builder=_summarize_profile_update,
        )
    )
    registry.register(
        AgentToolSpec(
            name="create_preregistration_draft",
            description="Créer un brouillon de préinscription pour une formation choisie par le candidat. Nécessite confirmation explicite.",
            args_schema=CreatePreregistrationDraftArgs,
            handler=_handle_create_preregistration_draft,
            allowed_actors=frozenset({"candidat"}),
            mutating=True,
            summary_builder=_summarize_preregistration,
        )
    )
    registry.register(
        AgentToolSpec(
            name="list_candidates_overview",
            description="Lister la vue d'ensemble des candidats inscrits (réservé aux responsables autorisés).",
            args_schema=EmptyCandidateArgs,
            handler=_handle_list_candidates_overview,
            allowed_actors=frozenset({"responsable"}),
            required_permissions=frozenset(
                {"academique", "entretien", "direction", "administration"}
            ),
            mutating=False,
        )
    )
