"""HTTP API for citation-grounded answers over official documents."""

from __future__ import annotations

import json
import logging
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.dependencies import get_optional_user
from app.config import settings
from app.db import get_db
from app.llm.base import (
    LLMBadResponseError,
    LLMContextLimitError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.errors import ChatAPIError
from app.llm.router import _error_for_llm_exception, _require_api_access
from app.llm.router import get_chat_service as get_existing_chat_service
from app.llm.service import ChatService
from app.models.identity import AppUser
from app.rag.embeddings import EmbeddingProvider
from app.rag.answer import answer_with_passages
from app.rag.service import answer_question
from app.rag.types import GroundedAnswer, RetrievedPassage
from app.schemas.rag import RAGAnswerRequest, RAGAnswerResponse, RAGSourceResponse
from app.services.visitor_sessions import (
    InvalidVisitorToken,
    VisitorSessionExpired,
    get_session_for_access_token,
)

logger = logging.getLogger(__name__)
RAG_PROMPT_VERSION = "rag_answer_v1.md"
MAX_RAG_BODY_BYTES = 64 * 1024
bearer_scheme = HTTPBearer(auto_error=False)
_LLM_ERRORS = (
    LLMBadResponseError,
    LLMContextLimitError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)


def _write_event(event: dict[str, object]) -> None:
    logger.info(json.dumps(event, ensure_ascii=False, separators=(",", ":")))


def _event_base(request: Request) -> dict[str, object]:
    return {
        "event": "rag_answer",
        "request_id": getattr(request.state, "request_id", ""),
        "provider": settings.llm_provider,
        "model": settings.llm_model,
    }


def _log_rejection(request: Request, *, status: int, error_code: str) -> None:
    event = _event_base(request)
    event.update(
        {
            "status": status,
            "latency_ms": 0,
            "passages_retrieved": 0,
            "passages_cited": 0,
            "error_code": error_code,
            "prompt_version": RAG_PROMPT_VERSION,
        }
    )
    _write_event(event)


class SafeRAGRoute(APIRoute):
    """Return the same safe validation-error contract as the chat API."""

    def get_route_handler(self):
        original_handler = super().get_route_handler()

        async def handler(request: Request) -> Response:
            content_length = request.headers.get("content-length")
            if content_length:
                try:
                    oversized = int(content_length) > MAX_RAG_BODY_BYTES
                except ValueError:
                    oversized = True
                if oversized:
                    _log_rejection(request, status=422, error_code="validation_error")
                    raise ChatAPIError(422, "validation_error", "The request is invalid.")
            try:
                return await original_handler(request)
            except RequestValidationError:
                _log_rejection(request, status=422, error_code="validation_error")
                raise ChatAPIError(422, "validation_error", "The request is invalid.") from None

        return handler


def get_rag_chat_service(request: Request) -> ChatService:
    try:
        return get_existing_chat_service(request)
    except ChatAPIError:
        _log_rejection(request, status=503, error_code="llm_unavailable")
        raise


def get_embedding_provider(request: Request) -> EmbeddingProvider:
    provider = getattr(request.app.state, "embedding_provider", None)
    if provider is None:
        _log_rejection(request, status=503, error_code="embedding_unavailable")
        raise ChatAPIError(503, "embedding_unavailable", "The retrieval service is unavailable.")
    return provider


def get_rag_client_key(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
    user: Annotated[AppUser | None, Depends(get_optional_user)],
) -> str:
    if user is not None:
        return f"user:{user.id}"
    if credentials is None:
        _log_rejection(request, status=401, error_code="unauthorized")
        raise ChatAPIError(401, "unauthorized", "A valid user or visitor token is required.")

    try:
        visitor_session = get_session_for_access_token(db, credentials.credentials)
    except VisitorSessionExpired:
        _log_rejection(request, status=410, error_code="visitor_session_expired")
        raise ChatAPIError(410, "visitor_session_expired", "The visitor session has expired.") from None
    except InvalidVisitorToken:
        _log_rejection(request, status=401, error_code="unauthorized")
        raise ChatAPIError(401, "unauthorized", "A valid user or visitor token is required.") from None
    return f"visitor:{visitor_session.id}"


def _source_response(passage: RetrievedPassage) -> RAGSourceResponse:
    excerpt = passage.text if len(passage.text) <= 300 else f"{passage.text[:297]}..."
    return RAGSourceResponse(
        passage_id=passage.passage_id,
        document_id=passage.document_id,
        version_id=passage.version_id,
        title=passage.title,
        category=passage.category,
        institution=passage.institution,
        page=passage.page_number,
        section=passage.section,
        score=passage.score,
        excerpt=excerpt,
    )


router = APIRouter(prefix="/api/v1/rag", tags=["rag"], route_class=SafeRAGRoute)


@router.post(
    "/answer",
    response_model=RAGAnswerResponse,
    responses={
        401: {"description": "Authentication or API key is required."},
        410: {"description": "Visitor session has expired."},
        422: {"description": "The request is invalid."},
        429: {"description": "The service is busy."},
        502: {"description": "The language model returned an invalid response."},
        503: {"description": "Retrieval or language model service is unavailable."},
        504: {"description": "The model request timed out."},
    },
)
async def answer_rag_question(
    payload: RAGAnswerRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    chat_service: Annotated[ChatService, Depends(get_rag_chat_service)],
    client_key: Annotated[str, Depends(get_rag_client_key)],
    _: Annotated[None, Depends(_require_api_access)],
) -> RAGAnswerResponse:
    started = time.perf_counter()
    metrics = {"passages_retrieved": 0}
    try:
        answer: GroundedAnswer = await answer_question(
            db,
            embedding_provider,
            chat_service,
            payload.question,
            institution_code=payload.institution,
            formation_id=payload.formation_id,
            category=payload.category,
            history=payload.history,
            client_key=client_key,
            on_retrieved=lambda count: metrics.__setitem__("passages_retrieved", count),
        )
    except _LLM_ERRORS as exc:
        error = _error_for_llm_exception(exc)
        event = _event_base(request)
        event.update(
            {
                "status": error.status_code,
                "latency_ms": round((time.perf_counter() - started) * 1000),
                "passages_retrieved": metrics["passages_retrieved"],
                "passages_cited": 0,
                "error_code": error.code,
                "prompt_version": RAG_PROMPT_VERSION,
            }
        )
        if settings.log_llm_content:
            event["question"] = payload.question
        _write_event(event)
        raise error from None
    except SQLAlchemyError:
        error = ChatAPIError(503, "database_unavailable", "The retrieval service is unavailable.")
        event = _event_base(request)
        event.update(
            {
                "status": error.status_code,
                "latency_ms": round((time.perf_counter() - started) * 1000),
                "passages_retrieved": metrics["passages_retrieved"],
                "passages_cited": 0,
                "error_code": error.code,
                "prompt_version": RAG_PROMPT_VERSION,
            }
        )
        if settings.log_llm_content:
            event["question"] = payload.question
        _write_event(event)
        raise error from None
    except Exception:
        error = ChatAPIError(500, "internal_error", "The request could not be completed.")
        event = _event_base(request)
        event.update(
            {
                "status": error.status_code,
                "latency_ms": round((time.perf_counter() - started) * 1000),
                "passages_retrieved": metrics["passages_retrieved"],
                "passages_cited": 0,
                "error_code": error.code,
                "prompt_version": RAG_PROMPT_VERSION,
            }
        )
        if settings.log_llm_content:
            event["question"] = payload.question
        _write_event(event)
        raise error from None

    if not answer.grounded:
        answer = await answer_with_passages(
            chat_service,
            payload.question,
            [],
            history=payload.history,
            client_key=client_key,
        )
    used_passages = answer.used_passages if answer.grounded else ()
    sources = [_source_response(passage) for passage in used_passages]
    event = _event_base(request)
    event.update(
        {
            "status": 200,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "passages_retrieved": metrics["passages_retrieved"],
            "passages_cited": len(sources),
            "error_code": None,
            "prompt_version": RAG_PROMPT_VERSION,
        }
    )
    if settings.log_llm_content:
        event["question"] = payload.question
        event["answer"] = answer.text
    _write_event(event)

    return RAGAnswerResponse(
        answer=answer.text,
        grounded=answer.grounded,
        sources=sources,
        model=answer.model,
        request_id=getattr(request.state, "request_id", ""),
    )
