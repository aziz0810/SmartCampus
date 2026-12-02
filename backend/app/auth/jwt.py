"""JWT creation and verification for authenticated SmartCampus users."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.config import settings

ALGORITHM = "HS256"
TOKEN_TYPE_ACCESS = "access"


def create_access_token(
    *,
    user_id: int,
    role_code: str,
    canonical_role: str,
    institution_id: int | None = None,
    ttl_minutes: int | None = None,
) -> str:
    """Create a signed short-lived JWT access token."""
    minutes = (
        ttl_minutes
        if ttl_minutes is not None
        else settings.jwt_access_token_ttl_minutes
    )
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role_code,
        "canonical_role": canonical_role,
        "institution_id": institution_id,
        "type": TOKEN_TYPE_ACCESS,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(payload, settings.effective_jwt_secret, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate an access JWT. Raises jwt.PyJWTError on invalid/expired tokens."""
    payload = jwt.decode(
        token,
        settings.effective_jwt_secret,
        algorithms=[ALGORITHM],
        options={"require": ["sub", "exp", "iat", "type"]},
    )
    if payload.get("type") != TOKEN_TYPE_ACCESS:
        raise jwt.InvalidTokenError("Unexpected token type.")
    return payload
