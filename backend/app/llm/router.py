from __future__ import annotations

import hmac
import json
import logging
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from app.config import settings
from app.llm.base import (
    LLMBadResponseError,
    LLMContextLimitError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.errors import ChatAPIError
from app.llm.schemas import ChatRequest, ChatResponse, ErrorResponse, UsageResponse
from app.llm.service import ChatService

logger = logging.getLogger(__name__)
PROMPT_VERSION = "system_orientation_v1.md"
MAX_CHAT_BODY_BYTES = 64 * 1024


class SafeChatRoute(APIRoute):
    """Normalize validation failures for chat routes without changing legacy APIs."""

    def get_route_handler(self):
        original_handler = super().get_route_handler()

        async def handler(request: Request) -> Response:
            content_length = request.headers.get("content-length")
            if content_length:
                try:
                    oversized = int(content_length) > MAX_CHAT_BODY_BYTES
                except ValueError:
                    oversized = True
                if oversized:
                    request_id = getattr(request.state, "request_id", "")
                    _write_event({
                        "event": "chat_request_rejected",
                        "request_id": request_id,
                        "provider": settings.llm_provider,
                        "model": settings.llm_model,
                        "status": 422,
                        "latency_ms": 0,
                        "prompt_tokens": None,
                        "completion_tokens": None,
                        "error_code": "validation_error",
                        "prompt_version": PROMPT_VERSION,
                    })
                    raise ChatAPIError(422, "validation_error", "The request is invalid.")
            try:
                return await original_handler(request)
            except RequestValidationError:
                _write_event({
                    "event": "chat_request_rejected",
                    "request_id": getattr(request.state, "request_id", ""),
                    "provider": settings.llm_provider,
                    "model": settings.llm_model,
                    "status": 422,
                    "latency_ms": 0,
                    "prompt_tokens": None,
                    "completion_tokens": None,
                    "error_code": "validation_error",
                    "prompt_version": PROMPT_VERSION,
                })
                raise ChatAPIError(422, "validation_error", "The request is invalid.") from None

        return handler


def get_chat_service(request: Request) -> ChatService:
    service = getattr(request.app.state, "chat_service", None)
    if service is None:
        raise ChatAPIError(503, "llm_unavailable", "The language model service is unavailable.")
    return service


def _require_api_access(request: Request) -> None:
    configured = settings.api_access_token
    if configured is None:
        return
    supplied = request.headers.get("X-API-Key", "")
    expected = configured.get_secret_value()
    if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        _write_event({
            "event": "chat_access_denied",
            "request_id": getattr(request.state, "request_id", ""),
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "status": 401,
            "latency_ms": 0,
            "prompt_tokens": None,
            "completion_tokens": None,
            "error_code": "unauthorized",
            "prompt_version": PROMPT_VERSION,
        })
        raise ChatAPIError(401, "unauthorized", "A valid API key is required.")


def _error_for_llm_exception(error: Exception) -> ChatAPIError:
    if isinstance(error, LLMContextLimitError):
        return ChatAPIError(
            422,
            "context_too_large",
            "There is more information than I can use in one answer. Try a narrower question.",
        )
    if isinstance(error, LLMTimeoutError):
        return ChatAPIError(504, "llm_timeout", "The language model request timed out.")
    if isinstance(error, LLMRateLimitError):
        return ChatAPIError(429, "rate_limited", "The service is busy. Please try again shortly.")
    if isinstance(error, LLMUnavailableError):
        return ChatAPIError(503, "llm_unavailable", "The language model service is unavailable.")
    if isinstance(error, LLMBadResponseError):
        return ChatAPIError(502, "llm_bad_response", "The language model returned an invalid response.")
    return ChatAPIError(502, "llm_bad_response", "The language model returned an invalid response.")


def _write_event(event: dict[str, object]) -> None:
    # JSON log line with a fixed allowlist of metadata. No URLs, headers, or
    # exception strings are accepted here.
    logger.info(json.dumps(event, ensure_ascii=False, separators=(",", ":")))


router = APIRouter(prefix="/api/v1", tags=["llm chat"], route_class=SafeChatRoute)
health_router = APIRouter(tags=["health"])


@router.post(
    "/chat",
    response_model=ChatResponse,
    responses={
        401: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def chat(
    payload: ChatRequest,
    request: Request,
    service: Annotated[ChatService, Depends(get_chat_service)],
    _: Annotated[None, Depends(_require_api_access)],
) -> ChatResponse:
    request_id = request.state.request_id
    started = time.perf_counter()
    client_key = request.client.host if request.client else "unknown"
    try:
        messages = service.build_messages(
            message=payload.message,
            history=payload.history,
            language_hint=payload.language_hint,
        )
        result = await service.chat(messages=messages, client_key=client_key)
    except (
        LLMBadResponseError,
        LLMContextLimitError,
        LLMRateLimitError,
        LLMTimeoutError,
        LLMUnavailableError,
    ) as exc:
        error = _error_for_llm_exception(exc)
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        _write_event({
            "event": "llm_request_failed",
            "request_id": request_id,
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "status": error.status_code,
            "latency_ms": elapsed_ms,
            "prompt_tokens": None,
            "completion_tokens": None,
            "error_code": error.code,
            "prompt_version": PROMPT_VERSION,
        })
        raise error from None
    except Exception:
        error = ChatAPIError(500, "internal_error", "The request could not be completed.")
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        _write_event({
            "event": "llm_request_failed",
            "request_id": request_id,
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "status": error.status_code,
            "latency_ms": elapsed_ms,
            "prompt_tokens": None,
            "completion_tokens": None,
            "error_code": error.code,
            "prompt_version": PROMPT_VERSION,
        })
        raise error from None

    elapsed_ms = round((time.perf_counter() - started) * 1000)
    event: dict[str, object] = {
        "event": "llm_request_completed",
        "request_id": request_id,
        "provider": result.provider,
        "model": result.model,
        "status": 200,
        "latency_ms": elapsed_ms,
        "prompt_tokens": result.usage.prompt_tokens,
        "completion_tokens": result.usage.completion_tokens,
        "error_code": None,
        "prompt_version": PROMPT_VERSION,
    }
    if settings.log_llm_content:
        event["user_message"] = payload.message
        event["reply"] = result.text
    _write_event(event)
    return ChatResponse(
        reply=result.text,
        model=result.model,
        provider=result.provider,
        request_id=request_id,
        latency_ms=elapsed_ms,
        usage=UsageResponse(
            prompt_tokens=result.usage.prompt_tokens,
            completion_tokens=result.usage.completion_tokens,
        ),
        grounded=False,
    )


@health_router.get("/health/llm")
async def health_llm(
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> dict[str, str]:
    try:
        availability = await service.provider.available_models([service.model])
    except (LLMBadResponseError, LLMTimeoutError, LLMUnavailableError):
        raise ChatAPIError(503, "llm_unavailable", "The language model service is unavailable.") from None
    if not availability.get(service.model, False):
        raise ChatAPIError(503, "llm_unavailable", "The configured language model is unavailable.")
    return {"status": "ok", "model": service.model}
