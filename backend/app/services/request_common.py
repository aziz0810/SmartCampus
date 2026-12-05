"""Shared rules for candidate requests (pre-registrations, equivalences,
appointments): errors, perimeter checks and status history.

Access rules (API design, doc 3):
- a candidate only ever sees their own records (404 otherwise, nothing revealed);
- a responsable needs a permission *on the institution concerned* (IIT/ISB).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.auth.roles import effective_staff_permissions, is_candidate_role, is_responsible_role
from app.models.applications import RequestStatusHistory
from app.models.identity import AppUser

READ_PERMISSIONS = frozenset({"academique", "entretien", "direction", "administration"})


class RequestNotFound(Exception):
    pass


class RequestForbidden(Exception):
    pass


class RequestConflict(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class RequestInvalid(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def now() -> datetime:
    return datetime.now(timezone.utc)


def is_candidate(user: AppUser) -> bool:
    return is_candidate_role(user.role.code)


def is_staff(user: AppUser) -> bool:
    return is_responsible_role(user.role.code)


def staff_has(db: Session, user: AppUser, institution_id: int, permissions: frozenset[str]) -> bool:
    return bool(effective_staff_permissions(db, user, institution_id=institution_id) & permissions)


def require_staff(db: Session, user: AppUser, institution_id: int, permissions: frozenset[str]) -> None:
    if not is_staff(user) or not staff_has(db, user, institution_id, permissions):
        raise RequestForbidden


def staff_institution_ids(db: Session, user: AppUser, permissions: frozenset[str]) -> set[int]:
    """Institutions where this responsable holds at least one of ``permissions``."""
    from app.models.catalog import Institution  # local import: avoid cycles

    return {
        institution_id
        for institution_id in db.scalars(select(Institution.id))
        if staff_has(db, user, institution_id, permissions)
    }


def ensure_can_read(
    db: Session, user: AppUser, *, candidate_id: int, institution_id: int
) -> None:
    """Candidate: own record only. Responsable: any read permission on the institution."""
    if is_candidate(user):
        if candidate_id != user.id:
            raise RequestNotFound
        return
    if is_staff(user) and staff_has(db, user, institution_id, READ_PERMISSIONS):
        return
    raise RequestNotFound


def record_history(
    db: Session,
    *,
    from_status: str | None,
    to_status: str,
    actor: AppUser | None,
    reason: str | None = None,
    **target: int,
) -> None:
    db.add(
        RequestStatusHistory(
            from_status=from_status,
            to_status=to_status,
            actor_id=actor.id if actor else None,
            reason=reason,
            **target,
        )
    )


def history_for(db: Session, **target: int) -> list[RequestStatusHistory]:
    ((column, value),) = target.items()
    return list(
        db.scalars(
            select(RequestStatusHistory)
            .where(getattr(RequestStatusHistory, column) == value)
            .order_by(RequestStatusHistory.changed_at, RequestStatusHistory.id)
        )
    )


def paginate(db: Session, statement: Select, page: int, size: int) -> tuple[list, int]:
    total = db.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    rows = list(db.scalars(statement.limit(size).offset((page - 1) * size)))
    return rows, total
