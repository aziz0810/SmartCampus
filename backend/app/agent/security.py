"""Security guard: permission checks, anti-repetition rate limiting, and explicit HITL confirmation."""

from __future__ import annotations

import asyncio
import inspect
import json
import time
import uuid
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.config_service import is_tool_allowed_by_config
from app.agent.registry import AgentActorContext, AgentToolSpec, ToolRegistry
from app.config import settings
from app.models.applications import AgentPendingAction


class PendingActionNotFound(Exception):
    pass


class PendingActionExpired(Exception):
    pass


class PendingActionAlreadyDecided(Exception):
    pass


@dataclass(frozen=True)
class ToolExecutionResult:
    tool_name: str
    status: str  # "ok" | "denied" | "rate_limited" | "loop_limit" | "invalid_args" | "unknown_tool" | "confirmation_required" | "error"
    output: dict[str, Any] | None = None
    reason: str | None = None
    pending_action: AgentPendingAction | None = None


class ToolRateLimiter:
    """Thread-safe sliding-window limiter preventing repetitive/abusive tool invocations."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._all_calls: dict[str, deque[float]] = {}
        self._identical_calls: dict[tuple[str, str], deque[float]] = {}

    def reset(self) -> None:
        with self._lock:
            self._all_calls.clear()
            self._identical_calls.clear()

    def check_and_record(
        self,
        *,
        actor_key: str,
        call_signature: str,
        max_per_minute: int | None = None,
        max_identical_per_minute: int | None = None,
    ) -> tuple[bool, str | None]:
        total_limit = (
            max_per_minute
            if max_per_minute is not None
            else settings.agent_tool_calls_per_minute
        )
        identical_limit = (
            max_identical_per_minute
            if max_identical_per_minute is not None
            else settings.agent_identical_tool_calls_per_minute
        )
        now = time.monotonic()
        cutoff = now - 60.0

        with self._lock:
            if len(self._all_calls) > 4096:
                for k in list(self._all_calls):
                    q = self._all_calls[k]
                    while q and q[0] <= cutoff:
                        q.popleft()
                    if not q:
                        del self._all_calls[k]
            if len(self._identical_calls) > 4096:
                for k in list(self._identical_calls):
                    q = self._identical_calls[k]
                    while q and q[0] <= cutoff:
                        q.popleft()
                    if not q:
                        del self._identical_calls[k]

            actor_events = self._all_calls.setdefault(actor_key, deque())
            while actor_events and actor_events[0] <= cutoff:
                actor_events.popleft()
            if len(actor_events) >= total_limit:
                return False, "Trop d'appels d'outils sur une courte période. Réessayez dans un instant."

            sig_key = (actor_key, call_signature)
            sig_events = self._identical_calls.setdefault(sig_key, deque())
            while sig_events and sig_events[0] <= cutoff:
                sig_events.popleft()
            if len(sig_events) >= identical_limit:
                return False, "Cet outil a déjà été appelé plusieurs fois avec les mêmes paramètres."

            actor_events.append(now)
            sig_events.append(now)
            return True, None


tool_rate_limiter = ToolRateLimiter()


def _canonical_signature(tool_name: str, args: dict[str, Any]) -> str:
    return f"{tool_name}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"


class AgentSecurityGuard:
    """Enforces permissions, turn/repetition bounds, and HITL confirmation before execution."""

    def __init__(self, registry: ToolRegistry, limiter: ToolRateLimiter | None = None) -> None:
        self.registry = registry
        self.limiter = limiter or tool_rate_limiter

    async def execute_batch(
        self,
        db: Session,
        actor: AgentActorContext,
        planned_calls: list[tuple[str, dict[str, Any]]],
        *,
        runtime_context: Mapping[str, Any] | None = None,
    ) -> list[ToolExecutionResult]:
        results: list[ToolExecutionResult] = []
        seen_in_turn: set[str] = set()
        max_per_turn = settings.agent_max_tool_calls_per_turn

        for index, (tool_name, raw_args) in enumerate(planned_calls):
            if index >= max_per_turn:
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="loop_limit",
                        reason=f"Nombre maximal d'outils par tour atteint ({max_per_turn}).",
                    )
                )
                continue

            spec = self.registry.get(tool_name)
            if spec is None:
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="unknown_tool",
                        reason=f"Outil inconnu : {tool_name}.",
                    )
                )
                continue

            # 1. Permission + admin configuration check BEFORE anything else
            allowed, deny_reason = is_tool_allowed_by_config(db, spec, actor)
            if not allowed:
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="denied",
                        reason=deny_reason,
                    )
                )
                continue

            # 2. Argument validation
            try:
                parsed_args = spec.args_schema.model_validate(raw_args)
            except ValidationError as exc:
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="invalid_args",
                        reason=f"Paramètres invalides : {exc.errors()[0].get('msg', 'erreur')}",
                    )
                )
                continue

            normalized = parsed_args.model_dump(mode="json")
            signature = _canonical_signature(tool_name, normalized)

            # 3. Per-turn duplicate call guard
            if signature in seen_in_turn:
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="loop_limit",
                        reason="Appel répétitif ignoré dans le même tour.",
                    )
                )
                continue
            seen_in_turn.add(signature)

            # 4. Sliding-window rate limiter across turns
            allowed_rate, rate_reason = self.limiter.check_and_record(
                actor_key=actor.actor_key,
                call_signature=signature,
            )
            if not allowed_rate:
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="rate_limited",
                        reason=rate_reason,
                    )
                )
                continue

            # 5. Mutating operations ALWAYS require explicit human confirmation
            if spec.mutating:
                pending = self._create_pending_action(
                    db, actor=actor, spec=spec, parsed_args=parsed_args, normalized_args=normalized
                )
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="confirmation_required",
                        reason="Une confirmation explicite de l'utilisateur est requise avant modification.",
                        pending_action=pending,
                        output={
                            "confirmation_required": True,
                            "action_id": str(pending.id),
                            "summary": pending.summary,
                        },
                    )
                )
                continue

            # 6. Execute read-only tool with timeout & normalized error envelope
            try:
                output = (
                    spec.handler(db, actor, parsed_args, runtime_context or {})
                    if spec.context_aware
                    else spec.handler(db, actor, parsed_args)
                )
                if inspect.isawaitable(output):
                    output = await asyncio.wait_for(output, timeout=spec.timeout_seconds)
            except TimeoutError:
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="timeout",
                        reason=f"L'outil a dépassé le délai maximal ({spec.timeout_seconds:.0f} s).",
                    )
                )
                continue
            except Exception as exc:
                results.append(
                    ToolExecutionResult(
                        tool_name=tool_name,
                        status="error",
                        reason=f"L'outil a échoué ({type(exc).__name__}).",
                    )
                )
                continue
            results.append(
                ToolExecutionResult(
                    tool_name=tool_name,
                    status="ok",
                    output=output,
                )
            )

        return results

    def _create_pending_action(
        self,
        db: Session,
        *,
        actor: AgentActorContext,
        spec: AgentToolSpec,
        parsed_args: Any,
        normalized_args: dict[str, Any],
    ) -> AgentPendingAction:
        assert actor.user is not None
        summary = (
            spec.summary_builder(parsed_args)
            if spec.summary_builder is not None
            else f"Confirmer l'exécution de {spec.name}."
        )
        if spec.context_summary_builder is not None:
            try:
                summary = spec.context_summary_builder(db, actor, parsed_args) or summary
            except Exception:  # never block a confirmation because of the recap
                pass
        now = datetime.now(timezone.utc)
        pending = AgentPendingAction(
            user_id=actor.user.id,
            conversation_id=actor.conversation_id,
            tool_name=spec.name,
            arguments_json=normalized_args,
            summary=summary,
            status="pending",
            expires_at=now + timedelta(minutes=settings.agent_confirmation_ttl_minutes),
        )
        db.add(pending)
        db.commit()
        db.refresh(pending)
        return pending

    def resolve_pending_action(
        self,
        db: Session,
        *,
        action_id: uuid.UUID,
        actor: AgentActorContext,
        approved: bool,
    ) -> AgentPendingAction:
        if actor.user is None:
            raise PendingActionNotFound

        action = db.scalar(
            select(AgentPendingAction)
            .where(
                AgentPendingAction.id == action_id,
                AgentPendingAction.user_id == actor.user.id,
            )
            .with_for_update()
        )
        if action is None:
            raise PendingActionNotFound

        if action.status != "pending":
            raise PendingActionAlreadyDecided

        now = datetime.now(timezone.utc)
        expires_at = action.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            action.status = "expired"
            action.decided_at = now
            db.commit()
            raise PendingActionExpired

        if not approved:
            action.status = "cancelled"
            action.decided_at = now
            db.commit()
            db.refresh(action)
            return action

        spec = self.registry.get(action.tool_name)
        allowed_now, deny_reason = (
            is_tool_allowed_by_config(db, spec, actor)
            if spec is not None
            else (False, "Outil inconnu au moment de l'exécution.")
        )
        if spec is None or not allowed_now:
            action.status = "cancelled"
            action.decided_at = now
            action.result_json = {
                "error": deny_reason or "Permissions insuffisantes au moment de l'exécution."
            }
            db.commit()
            db.refresh(action)
            return action

        parsed_args = spec.args_schema.model_validate(action.arguments_json)
        result = spec.handler(db, actor, parsed_args)
        action.status = "confirmed"
        action.decided_at = now
        action.result_json = result
        db.commit()
        db.refresh(action)
        return action
