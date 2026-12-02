"""FastAPI dependencies for identity verification and role/permission enforcement."""

from __future__ import annotations

from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.jwt import decode_access_token
from app.auth.roles import (
    effective_staff_permissions,
    is_candidate_role,
    is_responsible_role,
)
from app.db import get_db
from app.models.identity import AppUser

_bearer = HTTPBearer(auto_error=False)


def _unauthorized(detail: str = "Authentification requise.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _load_active_user(db: Session, token: str) -> AppUser:
    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise _unauthorized("Jeton d'accès invalide ou expiré.") from None

    user = db.scalar(
        select(AppUser)
        .options(joinedload(AppUser.role))
        .where(AppUser.id == user_id)
    )
    if user is None:
        raise _unauthorized("Jeton d'accès invalide ou expiré.")
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ce compte utilisateur est désactivé.",
        )
    return user


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> AppUser:
    """Resolve and validate the Bearer JWT into an active AppUser."""
    if credentials is None:
        raise _unauthorized()
    return _load_active_user(db, credentials.credentials)


def get_optional_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> AppUser | None:
    """Return the authenticated user if a valid Bearer JWT is supplied, else None."""
    if credentials is None:
        return None
    try:
        return _load_active_user(db, credentials.credentials)
    except HTTPException:
        return None


CurrentUser = Annotated[AppUser, Depends(get_current_user)]
OptionalUser = Annotated[AppUser | None, Depends(get_optional_user)]


def require_candidate(user: CurrentUser) -> AppUser:
    """Allow only authenticated candidates."""
    if not is_candidate_role(user.role.code):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Accès réservé aux candidats.",
        )
    return user


def require_responsible(user: CurrentUser) -> AppUser:
    """Allow only authenticated responsables / staff members."""
    if not is_responsible_role(user.role.code):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Accès réservé aux responsables.",
        )
    return user


CandidateUser = Annotated[AppUser, Depends(require_candidate)]
ResponsibleUser = Annotated[AppUser, Depends(require_responsible)]


def require_staff_permission(*allowed_permissions: str):
    """Enforce that the caller is a responsable with at least one listed permission."""

    def _dependency(
        user: ResponsibleUser,
        db: Annotated[Session, Depends(get_db)],
    ) -> AppUser:
        perms = effective_staff_permissions(db, user)
        if not (perms & set(allowed_permissions)):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permissions insuffisantes pour cette opération.",
            )
        return user

    return Depends(_dependency)
