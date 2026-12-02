"""Responsible and administration protected endpoints (/api/v1/responsible, /api/v1/admin)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.auth.dependencies import ResponsibleUser, require_staff_permission
from app.db import get_db
from app.models.identity import AppUser
from app.schemas.auth import StaffCreateRequest, UserOut, UserStatusUpdate
from app.services.auth import (
    EmailAlreadyExists,
    RoleNotFound,
    build_user_out,
    create_staff_user,
)

responsible_router = APIRouter(prefix="/api/v1/responsible", tags=["responsible"])
admin_router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

AdminUser = Annotated[AppUser, require_staff_permission("administration")]


@responsible_router.get("/me", response_model=UserOut)
def responsible_me(
    user: ResponsibleUser,
    db: Annotated[Session, Depends(get_db)],
) -> UserOut:
    """Return authenticated responsable identity, institution perimeter, and permissions."""
    return build_user_out(db, user)


@admin_router.get("/users", response_model=list[UserOut])
def list_users(
    _: AdminUser,
    db: Annotated[Session, Depends(get_db)],
) -> list[UserOut]:
    users = list(
        db.scalars(
            select(AppUser)
            .options(joinedload(AppUser.role))
            .order_by(AppUser.id.asc())
        ).all()
    )
    return [build_user_out(db, u) for u in users]


@admin_router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_staff_account(
    payload: StaffCreateRequest,
    admin: AdminUser,
    db: Annotated[Session, Depends(get_db)],
) -> UserOut:
    try:
        created = create_staff_user(
            db,
            email=payload.email,
            full_name=payload.full_name,
            password=payload.password,
            role_code=payload.role_code,
            institution_id=payload.institution_id,
            permissions=list(payload.permissions),
            granted_by=admin,
        )
    except EmailAlreadyExists as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Un compte existe déjà avec cette adresse email.",
        ) from exc
    except RoleNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return build_user_out(db, created)


@admin_router.patch("/users/{user_id}/status", response_model=UserOut)
def update_user_status(
    user_id: int,
    payload: UserStatusUpdate,
    admin: AdminUser,
    db: Annotated[Session, Depends(get_db)],
) -> UserOut:
    target = db.scalar(
        select(AppUser)
        .options(joinedload(AppUser.role))
        .where(AppUser.id == user_id)
    )
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Utilisateur introuvable.")
    if target.id == admin.id and not payload.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Impossible de désactiver votre propre compte.",
        )
    target.is_active = payload.is_active
    db.commit()
    db.refresh(target)
    return build_user_out(db, target)
