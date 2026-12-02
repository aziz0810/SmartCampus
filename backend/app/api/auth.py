"""Authentication API endpoints (/api/v1/auth)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.auth.dependencies import CurrentUser
from app.config import settings
from app.db import get_db
from app.schemas.auth import (
    AuthTokenResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    UserOut,
)
from app.services.auth import (
    EmailAlreadyExists,
    InactiveAccount,
    InvalidCredentials,
    InvalidRefreshToken,
    build_user_out,
    login_user,
    logout_user,
    refresh_auth_session,
    register_candidate,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _token_response(db: Session, user, access_token: str, refresh_token: str) -> AuthTokenResponse:
    return AuthTokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.jwt_access_token_ttl_minutes * 60,
        user=build_user_out(db, user),
    )


@router.post("/register", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    db: Annotated[Session, Depends(get_db)],
) -> AuthTokenResponse:
    try:
        user, access_token, refresh_token = register_candidate(
            db,
            email=payload.email,
            full_name=payload.full_name,
            password=payload.password,
            preferred_language=payload.preferred_language,
        )
    except EmailAlreadyExists as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Un compte existe déjà avec cette adresse email.",
        ) from exc
    return _token_response(db, user, access_token, refresh_token)


@router.post("/login", response_model=AuthTokenResponse)
def login(
    payload: LoginRequest,
    db: Annotated[Session, Depends(get_db)],
) -> AuthTokenResponse:
    try:
        user, access_token, refresh_token = login_user(
            db, email=payload.email, password=payload.password
        )
    except InvalidCredentials as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email ou mot de passe incorrect.",
        ) from exc
    except InactiveAccount as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ce compte utilisateur est désactivé.",
        ) from exc
    return _token_response(db, user, access_token, refresh_token)


@router.post("/refresh", response_model=AuthTokenResponse)
def refresh(
    payload: RefreshRequest,
    db: Annotated[Session, Depends(get_db)],
) -> AuthTokenResponse:
    try:
        user, access_token, refresh_token = refresh_auth_session(
            db, raw_refresh_token=payload.refresh_token
        )
    except InvalidRefreshToken as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Jeton de rafraîchissement invalide ou expiré.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except InactiveAccount as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ce compte utilisateur est désactivé.",
        ) from exc
    return _token_response(db, user, access_token, refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    payload: LogoutRequest,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    logout_user(db, raw_refresh_token=payload.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut)
def me(
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
) -> UserOut:
    return build_user_out(db, user)
