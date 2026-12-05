"""Role-protected candidate profile & staff candidate-directory APIs (/api/v1/candidates)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.agent.orientation import (
    OrientationArgs,
    recommend_formations,
    resolve_orientation_profile,
)
from app.agent.registry import AgentActorContext
from app.auth.dependencies import CandidateUser, require_staff_permission
from app.auth.roles import CANDIDATE_ROLE_CODES
from app.db import get_db
from app.models.applications import CandidateProfile, Conversation
from app.models.catalog import Qualification
from app.models.identity import AppUser, Role
from app.schemas.agent import FormationRecommendationOut, RecommendationsResponse
from app.schemas.conversations import (
    CandidateProfileOut,
    CandidateProfileUpdate,
    CandidateSummaryForStaff,
)
from app.services.conversations import ensure_candidate_profile

router = APIRouter(prefix="/api/v1/candidates", tags=["candidates"])

StaffReader = Annotated[
    AppUser,
    require_staff_permission("academique", "entretien", "direction", "administration"),
]


def _profile_out(user: AppUser, profile: CandidateProfile) -> CandidateProfileOut:
    return CandidateProfileOut(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        academic_level=profile.academic_level,
        qualification_id=profile.qualification_id,
        favorite_subjects=profile.favorite_subjects,
        interests=profile.interests,
        career_goal=profile.career_goal,
        constraints=profile.constraints,
        preferred_language=profile.preferred_language,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


@router.get("/me", response_model=CandidateProfileOut)
def get_my_profile(
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
) -> CandidateProfileOut:
    profile = ensure_candidate_profile(db, user.id)
    db.commit()
    db.refresh(profile)
    return _profile_out(user, profile)


@router.patch("/me", response_model=CandidateProfileOut)
def update_my_profile(
    payload: CandidateProfileUpdate,
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
) -> CandidateProfileOut:
    profile = ensure_candidate_profile(db, user.id)
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("qualification_id") is not None:
        if db.get(Qualification, updates["qualification_id"]) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Diplôme de référence introuvable.",
            )
    for field, value in updates.items():
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return _profile_out(user, profile)


@router.get("/me/recommendations", response_model=RecommendationsResponse)
def get_my_recommendations(
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
    diplome: Annotated[str | None, Query(max_length=255)] = None,
    niveau: Annotated[str | None, Query(max_length=255)] = None,
    domaine: Annotated[str | None, Query(max_length=255)] = None,
    objectifs: Annotated[str | None, Query(max_length=1000)] = None,
    moyenne: Annotated[float | None, Query(ge=0.0, le=20.0)] = None,
    institution: Annotated[str | None, Query(max_length=20)] = None,
) -> RecommendationsResponse:
    """Compare candidate profile with formation prerequisites and return explained recommendations."""
    actor = AgentActorContext.from_user(db, user, actor_key=f"user:{user.id}")
    args = OrientationArgs(
        diplome=diplome,
        niveau=niveau,
        domaine=domaine,
        objectifs=objectifs,
        moyenne=moyenne,
        institution=institution,
    )
    resolved = resolve_orientation_profile(db, actor=actor, args=args)
    result = recommend_formations(db, resolved)
    if not result["profile_complete"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Profil incomplet pour calculer des recommandations.",
                "missing_fields": result["missing_fields"],
                "follow_up_question": result["follow_up_question"],
            },
        )
    return RecommendationsResponse(
        profile_complete=True,
        profile_used=result["profile_used"],
        recommendations=[
            FormationRecommendationOut(**item) for item in result["recommendations"]
        ],
    )


@router.get("", response_model=list[CandidateSummaryForStaff])
def list_candidates_for_staff(
    _: StaffReader,
    db: Annotated[Session, Depends(get_db)],
) -> list[CandidateSummaryForStaff]:
    """List candidates (accessible only to responsables with staff permissions)."""
    rows = db.execute(
        select(
            AppUser,
            CandidateProfile,
            func.count(Conversation.id),
        )
        .join(Role, Role.id == AppUser.role_id)
        .outerjoin(CandidateProfile, CandidateProfile.user_id == AppUser.id)
        .outerjoin(Conversation, Conversation.candidate_id == AppUser.id)
        .where(func.lower(Role.code).in_(CANDIDATE_ROLE_CODES))
        .group_by(AppUser.id, CandidateProfile.id)
        .order_by(AppUser.id.desc())
    ).all()
    return [
        CandidateSummaryForStaff(
            user_id=candidate.id,
            email=candidate.email,
            full_name=candidate.full_name,
            is_active=candidate.is_active,
            academic_level=profile.academic_level if profile else None,
            preferred_language=profile.preferred_language if profile else None,
            conversation_count=int(conv_count),
            last_login_at=candidate.last_login_at,
        )
        for candidate, profile, conv_count in rows
    ]


@router.get("/{candidate_id}", response_model=CandidateProfileOut)
def get_candidate_for_staff(
    candidate_id: int,
    _: StaffReader,
    db: Annotated[Session, Depends(get_db)],
) -> CandidateProfileOut:
    candidate = db.scalar(
        select(AppUser)
        .options(joinedload(AppUser.role))
        .where(AppUser.id == candidate_id)
    )
    if candidate is None or candidate.role.code.casefold() not in CANDIDATE_ROLE_CODES:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidat introuvable.",
        )
    profile = ensure_candidate_profile(db, candidate.id)
    db.commit()
    db.refresh(profile)
    return _profile_out(candidate, profile)
