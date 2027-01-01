import time
from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.llm.base import (
    LLMBadResponseError,
    LLMContextLimitError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.router import PROMPT_VERSION, _error_for_llm_exception, _write_event, get_chat_service
from app.llm.service import ChatService
from app.schemas.visitor import (
    VisitorChatRequest,
    VisitorChatResponse,
    VisitorMessageAdded,
    VisitorMessageCreate,
    VisitorMessageResponse,
    VisitorSessionCreated,
)
from app.services.visitor_sessions import (
    InvalidVisitorToken,
    VisitorMessageLimitReached,
    VisitorSessionExpired,
    VisitorSessionNotFound,
    add_assistant_message,
    add_user_message,
    create_visitor_session,
    delete_visitor_session,
    get_recent_messages,
    start_chat_turn,
)

_SESSION_ERRORS = (
    VisitorSessionNotFound,
    VisitorSessionExpired,
    InvalidVisitorToken,
    VisitorMessageLimitReached,
)
_LLM_ERRORS = (
    LLMBadResponseError,
    LLMContextLimitError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)

router = APIRouter(prefix="/api/visitor-sessions", tags=["visitor sessions"])
bearer_scheme = HTTPBearer(auto_error=False)


def _access_token(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
) -> str:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A visitor session token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return credentials.credentials


def _raise_session_error(error: Exception) -> NoReturn:
    if isinstance(error, VisitorSessionNotFound):
        raise HTTPException(status_code=404, detail="Visitor session not found.") from error
    if isinstance(error, VisitorSessionExpired):
        raise HTTPException(status_code=410, detail="Visitor session has expired.") from error
    if isinstance(error, InvalidVisitorToken):
        raise HTTPException(
            status_code=401,
            detail="Invalid visitor session token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error
    if isinstance(error, VisitorMessageLimitReached):
        raise HTTPException(
            status_code=429,
            detail="Visitor session message limit reached.",
        ) from error
    raise error


@router.post("", response_model=VisitorSessionCreated, status_code=201)
def create_session(db: Annotated[Session, Depends(get_db)]) -> VisitorSessionCreated:
    session, access_token = create_visitor_session(db)
    return VisitorSessionCreated(
        session_id=session.id,
        access_token=access_token,
        expires_at=session.expires_at,
        message_limit=settings.visitor_session_max_messages,
        memory_limit=settings.visitor_memory_max_messages,
        messages_remaining=settings.visitor_session_max_messages,
    )


@router.get(
    "/{session_id}/messages",
    response_model=list[VisitorMessageResponse],
)
def list_messages(
    session_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    token: Annotated[str, Depends(_access_token)],
) -> list[VisitorMessageResponse]:
    try:
        return get_recent_messages(db, session_id, token)
    except (VisitorSessionNotFound, VisitorSessionExpired, InvalidVisitorToken) as exc:
        _raise_session_error(exc)


@router.post(
    "/{session_id}/messages",
    response_model=VisitorMessageAdded,
    status_code=201,
)
def append_message(
    session_id: UUID,
    payload: VisitorMessageCreate,
    db: Annotated[Session, Depends(get_db)],
    token: Annotated[str, Depends(_access_token)],
) -> VisitorMessageAdded:
    try:
        message, remaining = add_user_message(
            db, session_id, token, payload.content
        )
    except (
        VisitorSessionNotFound,
        VisitorSessionExpired,
        InvalidVisitorToken,
        VisitorMessageLimitReached,
    ) as exc:
        _raise_session_error(exc)
    return VisitorMessageAdded(
        message=VisitorMessageResponse.model_validate(message),
        messages_remaining=remaining,
    )


@router.delete("/{session_id}", status_code=204)
def delete_session(
    session_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    token: Annotated[str, Depends(_access_token)],
) -> Response:
    try:
        delete_visitor_session(db, session_id, token)
    except (VisitorSessionNotFound, VisitorSessionExpired, InvalidVisitorToken) as exc:
        _raise_session_error(exc)
    return Response(status_code=204)


@router.post("/{session_id}/chat", response_model=VisitorChatResponse)
async def chat_in_session(
    session_id: UUID,
    payload: VisitorChatRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    token: Annotated[str, Depends(_access_token)],
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> VisitorChatResponse:
    """Talk to the assistant with the session's temporary memory (SA-37).

    The visitor's message is stored first, so it is kept even when the model
    is unavailable (the client can simply retry). The model sees the recent
    memory window as history; its reply is stored as an assistant turn.
    """
    request_id = getattr(request.state, "request_id", "")
    try:
        history, user_message, remaining = await run_in_threadpool(
            start_chat_turn, db, session_id, token, payload.message
        )
    except _SESSION_ERRORS as exc:
        _raise_session_error(exc)

    started = time.perf_counter()
    try:
        messages = service.build_messages(
            message=payload.message,
            history=history,
            language_hint=payload.language_hint,
        )
        result = await service.chat(messages=messages, client_key=f"visitor:{session_id}")
    except _LLM_ERRORS as exc:
        error = _error_for_llm_exception(exc)
        _write_event({
            "event": "visitor_chat_failed",
            "request_id": request_id,
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "status": error.status_code,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "prompt_tokens": None,
            "completion_tokens": None,
            "error_code": error.code,
            "prompt_version": PROMPT_VERSION,
        })
        raise error from None

    try:
        assistant_message = await run_in_threadpool(
            add_assistant_message, db, session_id, result.text
        )
    except (VisitorSessionNotFound, VisitorSessionExpired) as exc:
        # The session ended (deleted or expired) while the model was answering.
        _raise_session_error(exc)

    _write_event({
        "event": "visitor_chat_completed",
        "request_id": request_id,
        "provider": result.provider,
        "model": result.model,
        "status": 200,
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "prompt_tokens": result.usage.prompt_tokens,
        "completion_tokens": result.usage.completion_tokens,
        "error_code": None,
        "prompt_version": PROMPT_VERSION,
    })
    return VisitorChatResponse(
        user_message=VisitorMessageResponse.model_validate(user_message),
        assistant_message=VisitorMessageResponse.model_validate(assistant_message),
        messages_remaining=remaining,
        model=result.model,
        request_id=request_id,
    )
