"""Pydantic schemas for authentication, user identity, and staff management."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    preferred_language: str | None = Field(default=None, max_length=20)

    @field_validator("full_name")
    @classmethod
    def full_name_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Le nom complet doit contenir au moins 2 caractères.")
        return cleaned


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


class StaffPermissionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    permission: str
    institution_id: int


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    canonical_role: Literal["candidat", "responsable"]
    institution_id: int | None
    permissions: list[StaffPermissionOut] = Field(default_factory=list)
    effective_permissions: list[str] = Field(default_factory=list)
    is_active: bool
    last_login_at: datetime | None


class AuthTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut


class StaffCreateRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=12, max_length=128)
    role_code: str = Field(default="responsable", max_length=30)
    institution_id: int | None = None
    permissions: list[Literal["academique", "entretien", "direction", "administration"]] = Field(
        default_factory=list
    )


class UserStatusUpdate(BaseModel):
    is_active: bool
