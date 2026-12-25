"""Agentic API endpoints: tool-enabled chat (visitor & authenticated), tool discovery, and HITL confirmations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.config_service import tools_enabled_for_actor
from app.agent.orchestrator import AgentOrchestrator, default_orchestrator
from app.agent.registry import AgentActorContext
from app.agent.security import (
    PendingActionAlreadyDecided,
    PendingActionExpired,
    PendingActionNotFound,
)
from app.auth.dependencies import CandidateUser, CurrentUser, OptionalUser
from app.config import settings
from app.db import get_db
from app.llm.base import (
    LLMBadResponseError,
    LLMContextLimitError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.router import _error_for_llm_exception, get_chat_service
from app.llm.schemas import ChatTurn, UsageResponse
from app.llm.service import ChatService
from app.models.applications import AgentPendingAction, Conversation, ConversationMessage
from app.schemas.agent import (
    AgentChatRequest,
    AgentChatResponse,
    AgentSessionChatRequest,
    AgentToolInfoOut,
    ConfirmActionRequest,
    ConfirmActionResponse,
    PendingConfirmationOut,
    ToolCallRecordOut,
)
from app.services.visitor_sessions import (
    InvalidVisitorToken,
    VisitorMessageLimitReached,
    VisitorSessionExpired,
    VisitorSessionNotFound,
    add_assistant_message,
    start_chat_turn,
)

agent_router = APIRouter(prefix="/api/v1/agent", tags=["agent"])
visitor_agent_router = APIRouter(prefix="/api/visitor-sessions", tags=["visitor sessions"])
conversation_agent_router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])

_bearer = HTTPBearer(auto_error=False)
_LLM_ERRORS = (
    LLMBadResponseError,
    LLMContextLimitError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)


def get_agent_orchestrator() -> AgentOrchestrator:
    return default_orchestrator


def _visitor_bearer(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A visitor session token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return credentials.credentials


def _to_response(
    result,
    *,
    request_id: str,
    messages_remaining: int | None = None,
) -> AgentChatResponse:
    return AgentChatResponse(
        reply=result.reply,
        intent=result.intent,
        detected_language=result.detected_language,
        grounded=result.grounded,
        sources=result.sources,
        tool_calls=[
            ToolCallRecordOut(tool_name=t.tool_name, status=t.status, reason=t.reason)
            for t in result.tool_executions
        ],
        pending_confirmations=[
            PendingConfirmationOut.model_validate(pc)
            for pc in result.pending_confirmations
        ],
        model=result.model,
        provider=result.provider,
        request_id=request_id,
        latency_ms=result.latency_ms,
        usage=UsageResponse(
            prompt_tokens=result.usage.prompt_tokens,
            completion_tokens=result.usage.completion_tokens,
        ),
        messages_remaining=messages_remaining,
    )


@agent_router.get("/tools", response_model=list[AgentToolInfoOut])
def list_available_tools(
    user: OptionalUser,
    db: Annotated[Session, Depends(get_db)],
    orchestrator: Annotated[AgentOrchestrator, Depends(get_agent_orchestrator)],
) -> list[AgentToolInfoOut]:
    """List the business tools permitted for the current caller role and admin configuration."""
    actor = AgentActorContext.from_user(db, user, actor_key="discovery")
    return [
        AgentToolInfoOut(**spec.schema_summary())
        for spec in tools_enabled_for_actor(db, orchestrator.registry, actor)
    ]


@agent_router.get("/mcp/tools")
def list_mcp_tools(
    user: OptionalUser,
    db: Annotated[Session, Depends(get_db)],
    orchestrator: Annotated[AgentOrchestrator, Depends(get_agent_orchestrator)],
) -> dict[str, object]:
    """Expose permitted business tools in Model Context Protocol (MCP) descriptor format."""
    actor = AgentActorContext.from_user(db, user, actor_key="mcp_discovery")
    return {
        "protocol": "mcp-tool-contract/v1",
        "actor_role": actor.actor_type,
        "tools": [
            spec.mcp_tool_definition()
            for spec in tools_enabled_for_actor(db, orchestrator.registry, actor)
        ],
    }


@agent_router.post("/chat", response_model=AgentChatResponse)
async def agent_chat(
    payload: AgentChatRequest,
    request: Request,
    user: OptionalUser,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[ChatService, Depends(get_chat_service)],
    orchestrator: Annotated[AgentOrchestrator, Depends(get_agent_orchestrator)],
) -> AgentChatResponse:
    """Stateless tool-enabled chat open to visitors without an account and authenticated users."""
    request_id = getattr(request.state, "request_id", "")
    client_host = request.client.host if request.client else "unknown"
    actor = AgentActorContext.from_user(
        db,
        user,
        actor_key=f"user:{user.id}" if user else f"visitor:{client_host}",
    )
    try:
        result = await orchestrator.run_turn(
            db=db,
            chat_service=service,
            actor=actor,
            message=payload.message,
            history=payload.history,
            language_hint=payload.language_hint,
            runtime_context={
                "embedding_provider": getattr(request.app.state, "embedding_provider", None)
            },
        )
    except _LLM_ERRORS as exc:
        raise _error_for_llm_exception(exc) from None
    return _to_response(result, request_id=request_id)


@visitor_agent_router.post("/{session_id}/agent-chat", response_model=AgentChatResponse)
async def visitor_session_agent_chat(
    session_id: UUID,
    payload: AgentSessionChatRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    token: Annotated[str, Depends(_visitor_bearer)],
    service: Annotated[ChatService, Depends(get_chat_service)],
    orchestrator: Annotated[AgentOrchestrator, Depends(get_agent_orchestrator)],
) -> AgentChatResponse:
    """Visitor-session chat with tool calling and temporary memory persistence."""
    request_id = getattr(request.state, "request_id", "")
    try:
        history, _user_msg, remaining = start_chat_turn(
            db, session_id, token, payload.message
        )
    except VisitorSessionNotFound as exc:
        raise HTTPException(404, "Visitor session not found.") from exc
    except VisitorSessionExpired as exc:
        raise HTTPException(410, "Visitor session has expired.") from exc
    except InvalidVisitorToken as exc:
        raise HTTPException(
            401, "Invalid visitor session token.", headers={"WWW-Authenticate": "Bearer"}
        ) from exc
    except VisitorMessageLimitReached as exc:
        raise HTTPException(429, "Visitor session message limit reached.") from exc

    actor = AgentActorContext.from_user(db, None, actor_key=f"visitor:{session_id}")
    try:
        result = await orchestrator.run_turn(
            db=db,
            chat_service=service,
            actor=actor,
            message=payload.message,
            history=list(history),
            language_hint=payload.language_hint,
            runtime_context={
                "embedding_provider": getattr(request.app.state, "embedding_provider", None)
            },
        )
    except _LLM_ERRORS as exc:
        raise _error_for_llm_exception(exc) from None

    try:
        add_assistant_message(db, session_id, result.reply, sources=result.sources)
    except (VisitorSessionNotFound, VisitorSessionExpired) as exc:
        raise HTTPException(410, "Visitor session has expired.") from exc

    return _to_response(result, request_id=request_id, messages_remaining=remaining)


@conversation_agent_router.post(
    "/{conversation_id}/agent-chat", response_model=AgentChatResponse
)
async def candidate_conversation_agent_chat(
    conversation_id: int,
    payload: AgentSessionChatRequest,
    request: Request,
    user: CandidateUser,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[ChatService, Depends(get_chat_service)],
    orchestrator: Annotated[AgentOrchestrator, Depends(get_agent_orchestrator)],
) -> AgentChatResponse:
    """Permanent candidate conversation chat with tools, RBAC, and HITL confirmations."""
    request_id = getattr(request.state, "request_id", "")
    conv = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.candidate_id == user.id,
        )
    )
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation introuvable.")

    recent_rows = list(
        reversed(
            db.scalars(
                select(ConversationMessage)
                .where(ConversationMessage.conversation_id == conv.id)
                .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
                .limit(settings.visitor_memory_max_messages)
            ).all()
        )
    )
    history = [
        ChatTurn(role=m.role, content=m.content[:2000])
        for m in recent_rows
        if m.role in ("user", "assistant") and m.content.strip()
    ]

    user_msg = ConversationMessage(
        conversation_id=conv.id,
        role="user",
        content=payload.message,
    )
    conv.updated_at = datetime.now(timezone.utc)
    db.add(user_msg)
    db.commit()

    actor = AgentActorContext.from_user(
        db, user, actor_key=f"user:{user.id}", conversation_id=conv.id
    )
    try:
        result = await orchestrator.run_turn(
            db=db,
            chat_service=service,
            actor=actor,
            message=payload.message,
            history=history,
            language_hint=payload.language_hint,
            runtime_context={
                "embedding_provider": getattr(request.app.state, "embedding_provider", None)
            },
        )
    except _LLM_ERRORS as exc:
        raise _error_for_llm_exception(exc) from None

    assistant_msg = ConversationMessage(
        conversation_id=conv.id,
        role="assistant",
        content=result.reply,
        detected_language=(result.detected_language or "en")[:20],
        intent=(result.intent or "general_chat")[:30],
        sources=result.sources or None,
    )
    conv.updated_at = datetime.now(timezone.utc)
    db.add(assistant_msg)
    db.commit()

    return _to_response(result, request_id=request_id)


@agent_router.get("/confirmations", response_model=list[PendingConfirmationOut])
def list_pending_confirmations(
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
) -> list[PendingConfirmationOut]:
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(AgentPendingAction)
        .where(
            AgentPendingAction.user_id == user.id,
            AgentPendingAction.status == "pending",
            AgentPendingAction.expires_at > now,
        )
        .order_by(AgentPendingAction.created_at.desc())
    ).all()
    return [
        PendingConfirmationOut(
            action_id=r.id,
            tool_name=r.tool_name,
            summary=r.summary,
            status=r.status,
            expires_at=r.expires_at,
        )
        for r in rows
    ]


@agent_router.post("/confirmations/{action_id}", response_model=ConfirmActionResponse)
def resolve_pending_confirmation(
    action_id: UUID,
    payload: ConfirmActionRequest,
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    orchestrator: Annotated[AgentOrchestrator, Depends(get_agent_orchestrator)],
) -> ConfirmActionResponse:
    """Explicitly approve or cancel a pending mutating agent action."""
    actor = AgentActorContext.from_user(db, user, actor_key=f"user:{user.id}")
    try:
        resolved = orchestrator.guard.resolve_pending_action(
            db, action_id=action_id, actor=actor, approved=payload.approved
        )
    except PendingActionNotFound as exc:
        raise HTTPException(404, "Action en attente introuvable.") from exc
    except PendingActionAlreadyDecided as exc:
        raise HTTPException(409, "Cette action a déjà été traitée.") from exc
    except PendingActionExpired as exc:
        raise HTTPException(410, "Cette demande de confirmation a expiré.") from exc

    return ConfirmActionResponse(
        action_id=resolved.id,
        tool_name=resolved.tool_name,
        status=resolved.status,  # type: ignore[arg-type]
        summary=resolved.summary,
        result=resolved.result_json,
        decided_at=resolved.decided_at,
    )
