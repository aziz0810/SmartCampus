"""Service for managing and enforcing predefined agent sources and business tools."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.registry import ActorKind, AgentActorContext, AgentToolSpec, ToolRegistry
from app.models.applications import AgentSourceConfig, AgentToolConfig
from app.models.identity import AppUser


class AgentConfigNotFound(Exception):
    pass


class AgentConfigValidationError(Exception):
    pass


@dataclass(frozen=True)
class PredefinedSource:
    source_key: str
    label: str
    description: str
    default_enabled: bool = True


PREDEFINED_SOURCES: tuple[PredefinedSource, ...] = (
    PredefinedSource(
        source_key="catalog_official",
        label="Catalogue officiel",
        description="Formations, programmes, conditions d'admission et tarifs officiels (is_demo=false).",
        default_enabled=True,
    ),
    PredefinedSource(
        source_key="catalog_demo",
        label="Catalogue de démonstration",
        description="Données fictives de démonstration utilisées en phase de pilote (is_demo=true).",
        default_enabled=True,
    ),
    PredefinedSource(
        source_key="institution_iit",
        label="Établissement IIT",
        description="Offre de formation, prérequis et frais rattachés à l'IIT.",
        default_enabled=True,
    ),
    PredefinedSource(
        source_key="institution_isb",
        label="Établissement ISB",
        description="Offre de formation, prérequis et frais rattachés à l'ISB.",
        default_enabled=True,
    ),
    PredefinedSource(
        source_key="published_documents",
        label="Documents officiels publiés (RAG)",
        description="Brochures, règlements et guides officiels publiés (status='published').",
        default_enabled=True,
    ),
)

_SOURCE_MAP: dict[str, PredefinedSource] = {
    s.source_key: s for s in PREDEFINED_SOURCES
}


@dataclass(frozen=True)
class EffectiveSourceConfig:
    source_key: str
    label: str
    description: str
    is_enabled: bool
    updated_by_id: int | None


@dataclass(frozen=True)
class EffectiveToolConfig:
    tool_name: str
    description: str
    mutating: bool
    is_enabled: bool
    allowed_actors: list[str]
    max_allowed_actors: list[str]
    updated_by_id: int | None


def get_effective_sources(db: Session) -> list[EffectiveSourceConfig]:
    overrides = {
        row.source_key: row
        for row in db.scalars(select(AgentSourceConfig)).all()
    }
    result: list[EffectiveSourceConfig] = []
    for src in PREDEFINED_SOURCES:
        ov = overrides.get(src.source_key)
        result.append(
            EffectiveSourceConfig(
                source_key=src.source_key,
                label=src.label,
                description=src.description,
                is_enabled=ov.is_enabled if ov is not None else src.default_enabled,
                updated_by_id=ov.updated_by_id if ov is not None else None,
            )
        )
    return result


def enabled_source_keys(db: Session) -> set[str]:
    return {s.source_key for s in get_effective_sources(db) if s.is_enabled}


def is_catalog_row_allowed(
    enabled_sources: set[str],
    *,
    institution_code: str | None,
    is_demo: bool,
) -> bool:
    if is_demo and "catalog_demo" not in enabled_sources:
        return False
    if not is_demo and "catalog_official" not in enabled_sources:
        return False
    if institution_code:
        code = institution_code.casefold()
        if code.startswith("iit") and "institution_iit" not in enabled_sources:
            return False
        if code.startswith("isb") and "institution_isb" not in enabled_sources:
            return False
    return True


def get_effective_tool_configs(
    db: Session, registry: ToolRegistry
) -> list[EffectiveToolConfig]:
    overrides = {
        row.tool_name: row
        for row in db.scalars(select(AgentToolConfig)).all()
    }
    configs: list[EffectiveToolConfig] = []
    for spec in registry.all_tools():
        ov = overrides.get(spec.name)
        max_actors = sorted(spec.allowed_actors)
        if ov is not None:
            # Never exceed code-defined security bounds
            allowed = [a for a in ov.allowed_actors if a in spec.allowed_actors]
            is_enabled = ov.is_enabled
            updated_by_id = ov.updated_by_id
        else:
            allowed = max_actors
            is_enabled = True
            updated_by_id = None
        configs.append(
            EffectiveToolConfig(
                tool_name=spec.name,
                description=spec.description,
                mutating=spec.mutating,
                is_enabled=is_enabled,
                allowed_actors=allowed,
                max_allowed_actors=max_actors,
                updated_by_id=updated_by_id,
            )
        )
    return configs


def is_tool_allowed_by_config(
    db: Session, spec: AgentToolSpec, actor: AgentActorContext
) -> tuple[bool, str | None]:
    if not spec.is_allowed_for(actor):
        reason = (
            "Vous devez être connecté en tant que candidat pour effectuer cette action."
            if "candidat" in spec.allowed_actors and actor.actor_type == "visitor"
            else "Permissions insuffisantes pour exécuter cet outil."
        )
        return False, reason

    ov = db.scalar(
        select(AgentToolConfig).where(AgentToolConfig.tool_name == spec.name)
    )
    if ov is None:
        return True, None
    if not ov.is_enabled:
        return False, f"L'outil « {spec.name} » est actuellement désactivé par l'administration."
    if actor.actor_type not in ov.allowed_actors:
        return False, f"L'outil « {spec.name} » n'est pas autorisé pour le rôle « {actor.actor_type} »."
    return True, None


def tools_enabled_for_actor(
    db: Session, registry: ToolRegistry, actor: AgentActorContext
) -> list[AgentToolSpec]:
    overrides = {
        row.tool_name: row
        for row in db.scalars(select(AgentToolConfig)).all()
    }
    allowed_specs: list[AgentToolSpec] = []
    for spec in registry.tools_for_actor(actor):
        ov = overrides.get(spec.name)
        if ov is not None:
            if not ov.is_enabled or actor.actor_type not in ov.allowed_actors:
                continue
        allowed_specs.append(spec)
    return allowed_specs


def update_source_config(
    db: Session,
    *,
    admin: AppUser,
    source_key: str,
    is_enabled: bool,
) -> EffectiveSourceConfig:
    if source_key not in _SOURCE_MAP:
        raise AgentConfigNotFound(f"Source prédéfinie inconnue : {source_key}")

    row = db.scalar(
        select(AgentSourceConfig).where(AgentSourceConfig.source_key == source_key)
    )
    if row is None:
        row = AgentSourceConfig(
            source_key=source_key,
            is_enabled=is_enabled,
            updated_by_id=admin.id,
        )
        db.add(row)
    else:
        row.is_enabled = is_enabled
        row.updated_by_id = admin.id
    db.commit()
    src = _SOURCE_MAP[source_key]
    return EffectiveSourceConfig(
        source_key=src.source_key,
        label=src.label,
        description=src.description,
        is_enabled=is_enabled,
        updated_by_id=admin.id,
    )


def update_tool_config(
    db: Session,
    *,
    registry: ToolRegistry,
    admin: AppUser,
    tool_name: str,
    is_enabled: bool,
    allowed_actors: Iterable[ActorKind] | None = None,
) -> EffectiveToolConfig:
    spec = registry.get(tool_name)
    if spec is None:
        raise AgentConfigNotFound(f"Outil prédéfini inconnu : {tool_name}")

    if allowed_actors is None:
        resolved_actors = sorted(spec.allowed_actors)
    else:
        actor_list = list(dict.fromkeys(allowed_actors))
        invalid = [a for a in actor_list if a not in spec.allowed_actors]
        if invalid:
            raise AgentConfigValidationError(
                f"Rôles non autorisés pour {tool_name} : {', '.join(invalid)}. "
                f"Maximum permis : {', '.join(sorted(spec.allowed_actors))}."
            )
        resolved_actors = actor_list

    row = db.scalar(
        select(AgentToolConfig).where(AgentToolConfig.tool_name == tool_name)
    )
    if row is None:
        row = AgentToolConfig(
            tool_name=tool_name,
            is_enabled=is_enabled,
            allowed_actors=resolved_actors,
            updated_by_id=admin.id,
        )
        db.add(row)
    else:
        row.is_enabled = is_enabled
        row.allowed_actors = resolved_actors
        row.updated_by_id = admin.id
    db.commit()
    return EffectiveToolConfig(
        tool_name=spec.name,
        description=spec.description,
        mutating=spec.mutating,
        is_enabled=is_enabled,
        allowed_actors=resolved_actors,
        max_allowed_actors=sorted(spec.allowed_actors),
        updated_by_id=admin.id,
    )
