from __future__ import annotations

import asyncio
from collections.abc import Mapping
from urllib.parse import urlsplit

import httpx

from app.llm.base import (
    LLMBadResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ProviderReply,
    TokenUsage,
)


class OllamaChatProvider:
    """Small async client for Ollama's non-streaming /api/chat endpoint."""

    def __init__(
        self,
        base_url: str,
        *,
        connect_timeout_seconds: float = 5.0,
        request_timeout_seconds: float = 120.0,
        context_tokens: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("LLM_BASE_URL must be an HTTP(S) URL without embedded credentials.")

        self.base_url = base_url.rstrip("/")
        self.request_timeout_seconds = request_timeout_seconds
        # Ollama's default window (4096) is smaller than an agent prompt with tool
        # results, which it then rejects with HTTP 400.
        self._context_options = {"num_ctx": context_tokens} if context_tokens else {}
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(
                timeout=None,
                connect=connect_timeout_seconds,
                read=None,
                write=connect_timeout_seconds,
                pool=connect_timeout_seconds,
            ),
            follow_redirects=False,
        )

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, object] | None = None,
    ) -> dict[str, object]:
        try:
            async with asyncio.timeout(self.request_timeout_seconds):
                response = await self.client.request(
                    method,
                    f"{self.base_url}{path}",
                    json=json_body,
                )
        except (TimeoutError, httpx.TimeoutException):
            raise LLMTimeoutError() from None
        except httpx.HTTPError:
            # Deliberately do not expose exception text: it can include URL data.
            raise LLMUnavailableError(retryable=True) from None

        if response.status_code >= 500:
            raise LLMUnavailableError(retryable=True)

        try:
            payload = response.json()
        except ValueError:
            if response.status_code == 404 and path == "/api/tags":
                raise LLMUnavailableError() from None
            if response.is_error:
                raise LLMBadResponseError() from None
            raise LLMBadResponseError() from None

        if response.status_code == 404:
            # A missing model is an unavailable service; this backend uses one model.
            upstream_error = payload.get("error")
            if path == "/api/chat" and isinstance(upstream_error, str) and "not found" in upstream_error.lower():
                raise LLMUnavailableError()
            if path == "/api/tags":
                raise LLMUnavailableError()
            raise LLMBadResponseError()
        if response.status_code == 429:
            raise LLMUnavailableError()
        if response.status_code >= 400:
            raise LLMBadResponseError()
        if not isinstance(payload, dict):
            raise LLMBadResponseError()
        if payload.get("error"):
            error_text = str(payload["error"]).lower()
            if "not found" in error_text or "not installed" in error_text:
                raise LLMUnavailableError()
            raise LLMBadResponseError()
        return payload

    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_output_tokens: int,
        keep_alive: str,
    ) -> ProviderReply:
        request_body: dict[str, object] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "keep_alive": keep_alive,
            "options": {
                "temperature": temperature,
                "num_predict": max_output_tokens,
                "repeat_penalty": 1.15,
                **self._context_options,
            },
        }
        if model.split(":", 1)[0].lower().startswith("qwen3"):
            # Ollama documents `think: false` on /api/chat; keep the returned
            # answer separate from private reasoning when supported by Qwen3.
            request_body["think"] = False

        payload = await self._request_json("POST", "/api/chat", json_body=request_body)
        message = payload.get("message")
        if not isinstance(message, Mapping) or not isinstance(message.get("content"), str):
            raise LLMBadResponseError()
        text = message["content"]
        if not text.strip():
            raise LLMBadResponseError()

        return ProviderReply(
            text=text,
            usage=TokenUsage(
                prompt_tokens=_nonnegative_int(payload.get("prompt_eval_count")),
                completion_tokens=_nonnegative_int(payload.get("eval_count")),
            ),
        )

    async def available_models(self, models: list[str]) -> dict[str, bool]:
        payload = await self._request_json("GET", "/api/tags")
        installed = payload.get("models")
        if not isinstance(installed, list):
            raise LLMBadResponseError()
        names = {
            item["name"]
            for item in installed
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        return {model: _tag_is_installed(model, names) for model in models}

    async def warmup(self, *, model: str, keep_alive: str) -> None:
        body: dict[str, object] = {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "stream": False,
            "keep_alive": keep_alive,
            "options": {"temperature": 0, "num_predict": 1, **self._context_options},
        }
        if model.split(":", 1)[0].lower().startswith("qwen3"):
            body["think"] = False
        await self._request_json("POST", "/api/chat", json_body=body)

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()


def _tag_is_installed(requested: str, installed: set[str]) -> bool:
    if requested in installed:
        return True
    if ":" not in requested:
        return f"{requested}:latest" in installed
    return False


def _nonnegative_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None
