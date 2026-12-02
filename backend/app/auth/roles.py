"""Role definitions and staff permission resolution."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.applications import STAFF_PERMISSIONS, StaffPermission
from app.models.identity import AppUser

ROLE_CANDIDAT = "candidat"
ROLE_RESPONSABLE = "responsable"

# Support both canonical French role codes (SA-13 / Conception) and demo seed codes (SA-17).
CANDIDATE_ROLE_CODES = frozenset({"candidat", "candidate"})
STAFF_ROLE_CODES = frozenset(
    {
        "responsable",
        "admin",
        "academic_officer",
        "finance_officer",
        "interview_officer",
        "institution_officer",
    }
)

# Default staff permissions implied by SA-17 demo officer roles when no explicit
# StaffPermission rows exist yet. Explicit StaffPermission rows always combine additively.
_SEED_ROLE_DEFAULT_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset(STAFF_PERMISSIONS),
    "academic_officer": frozenset({"academique"}),
    "interview_officer": frozenset({"entretien"}),
    "institution_officer": frozenset({"direction"}),
    "finance_officer": frozenset({"administration"}),
}


def canonical_role(role_code: str) -> str:
    """Normalize a database role code to 'candidat' or 'responsable'."""
    normalized = role_code.casefold()
    if normalized in CANDIDATE_ROLE_CODES:
        return ROLE_CANDIDAT
    if normalized in STAFF_ROLE_CODES:
        return ROLE_RESPONSABLE
    return normalized


def is_candidate_role(role_code: str) -> bool:
    return canonical_role(role_code) == ROLE_CANDIDAT


def is_responsible_role(role_code: str) -> bool:
    return canonical_role(role_code) == ROLE_RESPONSABLE


def list_staff_permissions(db: Session, user_id: int) -> list[StaffPermission]:
    return list(
        db.scalars(
            select(StaffPermission)
            .where(StaffPermission.user_id == user_id)
            .order_by(StaffPermission.institution_id, StaffPermission.permission)
        ).all()
    )


def effective_staff_permissions(
    db: Session,
    user: AppUser,
    *,
    institution_id: int | None = None,
) -> set[str]:
    """Return effective staff permissions for a responsable/staff user.

    Combines explicit ``staff_permission`` rows (optionally filtered by
    ``institution_id``) with baseline permissions for legacy demo seed roles.
    If ``institution_id`` is given and the user has an ``institution_id`` set,
    only matching-institution permissions (or global admin) apply.
    """
    if not is_responsible_role(user.role.code):
        return set()

    rows = list_staff_permissions(db, user.id)
    perms: set[str] = set()
    for row in rows:
        if institution_id is None or row.institution_id == institution_id:
            perms.add(row.permission)

    role_defaults = _SEED_ROLE_DEFAULT_PERMISSIONS.get(user.role.code.casefold(), frozenset())
    if role_defaults:
        if institution_id is None or user.institution_id is None or user.institution_id == institution_id:
            perms |= role_defaults
    return perms
