"""Tool registry, actor context, and typed tool specifications."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth.roles import canonical_role, effective_staff_permissions
from app.models.identity import AppUser

ActorKind = Literal["visitor", "candidat", "responsable"]


@dataclass(frozen=True)
class AgentActorContext:
    """Verified identity & permissions inherited by every agent tool call."""

    actor_type: ActorKind
    actor_key: str
    user: AppUser | None = None
    permissions: frozenset[str] = field(default_factory=frozenset)
    conversation_id: int | None = None

    @classmethod
    def from_user(
        cls,
        db: Session,
        user: AppUser | None,
        *,
        actor_key: str,
        conversation_id: int | None = None,
    ) -> "AgentActorContext":
        if user is None:
            return cls(
                actor_type="visitor",
                actor_key=actor_key,
                user=None,
                permissions=frozenset(),
                conversation_id=None,
            )
        canon = canonical_role(user.role.code)
        if canon == "responsable":
            perms = frozenset(effective_staff_permissions(db, user))
            return cls(
                actor_type="responsable",
                actor_key=f"user:{user.id}",
                user=user,
                permissions=perms,
                conversation_id=None,
            )
        return cls(
            actor_type="candidat",
            actor_key=f"user:{user.id}",
            user=user,
            permissions=frozenset(),
            conversation_id=conversation_id,
        )


ToolHandler = Callable[..., dict[str, Any] | Awaitable[dict[str, Any]]]
SummaryBuilder = Callable[[BaseModel], str]
# Optional richer recap that may read the database (e.g. slot date, formation
# name). It must only describe the caller's own data.
ContextSummaryBuilder = Callable[[Session, "AgentActorContext", BaseModel], str]


@dataclass(frozen=True)
class AgentToolSpec:
    """Declarative specification of one business tool callable by the agent."""

    name: str
    description: str
    args_schema: type[BaseModel]
    handler: ToolHandler
    allowed_actors: frozenset[ActorKind]
    required_permissions: frozenset[str] = field(default_factory=frozenset)
    mutating: bool = False
    grounding_source: bool = False
    context_aware: bool = False
    summary_builder: SummaryBuilder | None = None
    context_summary_builder: ContextSummaryBuilder | None = None
    # MCP-compatible contract metadata (timeout, routing guidance, category)
    timeout_seconds: float = 15.0
    when_to_use: str = ""
    when_not_to_use: str = ""
    category: str = "catalog"

    def is_allowed_for(self, actor: AgentActorContext) -> bool:
        if actor.actor_type not in self.allowed_actors:
            return False
        if self.required_permissions and not (actor.permissions & self.required_permissions):
            return False
        return True

    def schema_summary(self) -> dict[str, Any]:
        props = self.args_schema.model_json_schema().get("properties", {})
        required = self.args_schema.model_json_schema().get("required", [])
        desc = self.description
        if self.when_to_use:
            desc += f" Use when: {self.when_to_use}."
        if self.when_not_to_use:
            desc += f" Do NOT use when: {self.when_not_to_use}."
        return {
            "name": self.name,
            "description": desc,
            "mutating": self.mutating,
            "allowed_actors": sorted(self.allowed_actors),
            "timeout_seconds": self.timeout_seconds,
            "category": self.category,
            "parameters": {
                k: {
                    "type": v.get("type") or [t.get("type") for t in v.get("anyOf", []) if "type" in t],
                    "description": v.get("description", ""),
                }
                for k, v in props.items()
            },
            "required": required,
        }

    def mcp_tool_definition(self) -> dict[str, Any]:
        """Return a Model Context Protocol (MCP) compatible tool descriptor."""
        desc = self.description
        if self.when_to_use:
            desc += f" When to use: {self.when_to_use}."
        if self.when_not_to_use:
            desc += f" When NOT to use: {self.when_not_to_use}."
        return {
            "name": self.name,
            "description": desc,
            "inputSchema": self.args_schema.model_json_schema(),
            "annotations": {
                "readOnlyHint": not self.mutating,
                "destructiveHint": self.mutating,
                "openWorldHint": self.name == "search_official_documents",
                "requiresConfirmation": self.mutating,
                "timeoutSeconds": self.timeout_seconds,
                "category": self.category,
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, AgentToolSpec] = {}

    def register(self, spec: AgentToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"Duplicate tool registration: {spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> AgentToolSpec | None:
        return self._tools.get(name)

    def all_tools(self) -> list[AgentToolSpec]:
        return list(self._tools.values())

    def tools_for_actor(self, actor: AgentActorContext) -> list[AgentToolSpec]:
        return [spec for spec in self._tools.values() if spec.is_allowed_for(actor)]
