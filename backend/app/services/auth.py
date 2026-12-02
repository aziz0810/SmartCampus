"""Authentication service: registration, login, token refresh/rotation, logout."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload

from app.auth.jwt import create_access_token
from app.auth.password import hash_password, needs_rehash, verify_dummy, verify_password
from app.auth.roles import (
    CANDIDATE_ROLE_CODES,
    ROLE_CANDIDAT,
    canonical_role,
    effective_staff_permissions,
    list_staff_permissions,
)
from app.config import settings
from app.models.applications import CandidateProfile, StaffPermission
from app.models.identity import AppUser, AuthRefreshToken, Role
from app.schemas.auth import StaffPermissionOut, UserOut


class InvalidCredentials(Exception):
    pass


class InactiveAccount(Exception):
    pass


class EmailAlreadyExists(Exception):
    pass


class RoleNotFound(Exception):
    pass


class InvalidRefreshToken(Exception):
    pass


def _hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _resolve_candidate_role(db: Session) -> Role:
    role = db.scalar(select(Role).where(Role.code == ROLE_CANDIDAT))
    if role is not None:
        return role
    for alias in CANDIDATE_ROLE_CODES:
        role = db.scalar(select(Role).where(func.lower(Role.code) == alias))
        if role is not None:
            return role
    role = Role(code=ROLE_CANDIDAT, name="Candidat")
    db.add(role)
    db.flush()
    return role


def _issue_tokens(db: Session, user: AppUser) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    canon = canonical_role(user.role.code)
    access_token = create_access_token(
        user_id=user.id,
        role_code=user.role.code,
        canonical_role=canon,
        institution_id=user.institution_id,
    )
    raw_refresh = secrets.token_urlsafe(48)
    refresh_row = AuthRefreshToken(
        user_id=user.id,
        token_hash=_hash_refresh_token(raw_refresh),
        expires_at=now + timedelta(days=settings.refresh_token_ttl_days),
    )
    db.add(refresh_row)
    return access_token, raw_refresh


def build_user_out(db: Session, user: AppUser) -> UserOut:
    perms = list_staff_permissions(db, user.id)
    effective = sorted(effective_staff_permissions(db, user))
    canon = canonical_role(user.role.code)
    canonical_literal = "candidat" if canon == "candidat" else "responsable"
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role.code,
        canonical_role=canonical_literal,
        institution_id=user.institution_id,
        permissions=[StaffPermissionOut.model_validate(p) for p in perms],
        effective_permissions=effective,
        is_active=user.is_active,
        last_login_at=user.last_login_at,
    )


def register_candidate(
    db: Session,
    *,
    email: str,
    full_name: str,
    password: str,
    preferred_language: str | None = None,
) -> tuple[AppUser, str, str]:
    """Create a candidate account + CandidateProfile and issue auth tokens."""
    normalized_email = _normalize_email(email)
    existing = db.scalar(
        select(AppUser).where(func.lower(AppUser.email) == normalized_email)
    )
    if existing is not None:
        raise EmailAlreadyExists

    role = _resolve_candidate_role(db)
    now = datetime.now(timezone.utc)
    user = AppUser(
        email=normalized_email,
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role_id=role.id,
        last_login_at=now,
    )
    db.add(user)
    db.flush()

    profile = CandidateProfile(
        user_id=user.id,
        preferred_language=preferred_language,
    )
    db.add(profile)
    db.flush()

    # Ensure relationship is populated before token generation
    user.role = role
    access_token, refresh_token = _issue_tokens(db, user)
    db.commit()
    db.refresh(user)
    return user, access_token, refresh_token


def login_user(db: Session, *, email: str, password: str) -> tuple[AppUser, str, str]:
    """Verify credentials with Argon2 and return (user, access_token, refresh_token)."""
    normalized_email = _normalize_email(email)
    user = db.scalar(
        select(AppUser)
        .options(joinedload(AppUser.role))
        .where(func.lower(AppUser.email) == normalized_email)
    )
    if user is None:
        verify_dummy(password)
        raise InvalidCredentials

    if not verify_password(password, user.password_hash):
        raise InvalidCredentials

    if not user.is_active:
        raise InactiveAccount

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    user.last_login_at = datetime.now(timezone.utc)
    access_token, refresh_token = _issue_tokens(db, user)
    db.commit()
    db.refresh(user)
    return user, access_token, refresh_token


def refresh_auth_session(db: Session, *, raw_refresh_token: str) -> tuple[AppUser, str, str]:
    """Rotate a refresh token, detecting token reuse."""
    token_hash = _hash_refresh_token(raw_refresh_token)
    row = db.scalar(
        select(AuthRefreshToken)
        .where(AuthRefreshToken.token_hash == token_hash)
        .with_for_update()
    )
    if row is None:
        raise InvalidRefreshToken

    now = datetime.now(timezone.utc)
    if row.revoked_at is not None:
        # Refresh token reuse detected -> revoke all active tokens for this user
        db.execute(
            update(AuthRefreshToken)
            .where(
                AuthRefreshToken.user_id == row.user_id,
                AuthRefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        db.commit()
        raise InvalidRefreshToken

    expires_at = row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        row.revoked_at = now
        db.commit()
        raise InvalidRefreshToken

    user = db.scalar(
        select(AppUser)
        .options(joinedload(AppUser.role))
        .where(AppUser.id == row.user_id)
    )
    if user is None or not user.is_active:
        row.revoked_at = now
        db.commit()
        raise InvalidRefreshToken if user is None else InactiveAccount

    row.revoked_at = now
    access_token, new_refresh_token = _issue_tokens(db, user)
    db.commit()
    return user, access_token, new_refresh_token


def logout_user(db: Session, *, raw_refresh_token: str) -> None:
    """Revoke the supplied refresh token (idempotent)."""
    token_hash = _hash_refresh_token(raw_refresh_token)
    row = db.scalar(
        select(AuthRefreshToken).where(AuthRefreshToken.token_hash == token_hash)
    )
    if row is not None and row.revoked_at is None:
        row.revoked_at = datetime.now(timezone.utc)
        db.commit()


def create_staff_user(
    db: Session,
    *,
    email: str,
    full_name: str,
    password: str,
    role_code: str,
    institution_id: int | None,
    permissions: list[str],
    granted_by: AppUser,
) -> AppUser:
    """Admin-only helper to create a responsable/staff account with permissions."""
    normalized_email = _normalize_email(email)
    if db.scalar(select(AppUser).where(func.lower(AppUser.email) == normalized_email)) is not None:
        raise EmailAlreadyExists

    role = db.scalar(select(Role).where(Role.code == role_code))
    if role is None:
        raise RoleNotFound(f"Rôle '{role_code}' introuvable.")

    user = AppUser(
        email=normalized_email,
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role_id=role.id,
        institution_id=institution_id,
        is_active=True,
    )
    db.add(user)
    db.flush()

    if permissions and institution_id is not None:
        for perm in set(permissions):
            db.add(
                StaffPermission(
                    user_id=user.id,
                    permission=perm,
                    institution_id=institution_id,
                    granted_by_id=granted_by.id,
                )
            )
    db.commit()
    db.refresh(user)
    return user
