"""Responsible and administration protected endpoints (/api/v1/responsible, /api/v1/admin)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.agent.config_service import (
    AgentConfigNotFound,
    AgentConfigValidationError,
    get_effective_sources,
    get_effective_tool_configs,
    update_source_config,
    update_tool_config,
)
from app.agent.orchestrator import default_registry
from app.auth.dependencies import ResponsibleUser, require_staff_permission
from app.db import get_db
from app.models.identity import AppUser
from app.schemas.agent import (
    AgentConfigResponse,
    AgentSourceConfigOut,
    AgentSourceConfigUpdate,
    AgentToolConfigOut,
    AgentToolConfigUpdate,
)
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
ConfigReader = Annotated[
    AppUser,
    require_staff_permission("academique", "entretien", "direction", "administration"),
]
ConfigEditor = Annotated[
    AppUser,
    require_staff_permission("administration", "direction"),
]


@responsible_router.get("/me", response_model=UserOut)
def responsible_me(
    user: ResponsibleUser,
    db: Annotated[Session, Depends(get_db)],
) -> UserOut:
    """Return authenticated responsable identity, institution perimeter, and permissions."""
    return build_user_out(db, user)


@responsible_router.get("/agent-config", response_model=AgentConfigResponse)
def get_agent_configuration(
    _: ConfigReader,
    db: Annotated[Session, Depends(get_db)],
) -> AgentConfigResponse:
    """List predefined agent sources and business tools with their authorization status."""
    return AgentConfigResponse(
        sources=[
            AgentSourceConfigOut(
                source_key=s.source_key,
                label=s.label,
                description=s.description,
                is_enabled=s.is_enabled,
                updated_by_id=s.updated_by_id,
            )
            for s in get_effective_sources(db)
        ],
        tools=[
            AgentToolConfigOut(
                tool_name=t.tool_name,
                description=t.description,
                mutating=t.mutating,
                is_enabled=t.is_enabled,
                allowed_actors=t.allowed_actors,  # type: ignore[arg-type]
                max_allowed_actors=t.max_allowed_actors,  # type: ignore[arg-type]
                updated_by_id=t.updated_by_id,
            )
            for t in get_effective_tool_configs(db, default_registry)
        ],
    )


@responsible_router.put(
    "/agent-config/sources/{source_key}", response_model=AgentSourceConfigOut
)
def update_agent_source_configuration(
    source_key: str,
    payload: AgentSourceConfigUpdate,
    staff: ConfigEditor,
    db: Annotated[Session, Depends(get_db)],
) -> AgentSourceConfigOut:
    """Enable or disable a predefined agent data source (administration/direction)."""
    try:
        updated = update_source_config(
            db, admin=staff, source_key=source_key, is_enabled=payload.is_enabled
        )
    except AgentConfigNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AgentSourceConfigOut(
        source_key=updated.source_key,
        label=updated.label,
        description=updated.description,
        is_enabled=updated.is_enabled,
        updated_by_id=updated.updated_by_id,
    )


@responsible_router.put(
    "/agent-config/tools/{tool_name}", response_model=AgentToolConfigOut
)
def update_agent_tool_configuration(
    tool_name: str,
    payload: AgentToolConfigUpdate,
    staff: ConfigEditor,
    db: Annotated[Session, Depends(get_db)],
) -> AgentToolConfigOut:
    """Enable/disable a predefined business tool and restrict its allowed roles."""
    try:
        updated = update_tool_config(
            db,
            registry=default_registry,
            admin=staff,
            tool_name=tool_name,
            is_enabled=payload.is_enabled,
            allowed_actors=payload.allowed_actors,
        )
    except AgentConfigNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentConfigValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AgentToolConfigOut(
        tool_name=updated.tool_name,
        description=updated.description,
        mutating=updated.mutating,
        is_enabled=updated.is_enabled,
        allowed_actors=updated.allowed_actors,  # type: ignore[arg-type]
        max_allowed_actors=updated.max_allowed_actors,  # type: ignore[arg-type]
        updated_by_id=updated.updated_by_id,
    )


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
