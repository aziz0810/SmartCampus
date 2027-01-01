from __future__ import annotations

import asyncio
import math
from collections.abc import Sequence
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from app.config import settings
from app.llm.base import LLMBadResponseError, LLMTimeoutError, LLMUnavailableError


class EmbeddingProvider(Protocol):
    """Async interface implemented by embedding providers."""

    async def embed(
        self,
        *,
        model: str,
        texts: Sequence[str],
        batch_size: int,
        expected_dimension: int,
    ) -> list[list[float]]: ...


class OllamaEmbeddingProvider:
    """Async Ollama ``/api/embed`` client with bounded, validated batches."""

    def __init__(
        self,
        base_url: str,
        *,
        connect_timeout_seconds: float = 5.0,
        request_timeout_seconds: float = 120.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        try:
            parsed = urlsplit(base_url)
            valid_port = parsed.port is None or 1 <= parsed.port <= 65535
        except ValueError:
            valid_port = False
            parsed = urlsplit("")
        if (
            not valid_port
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("LLM_BASE_URL must be an HTTP(S) URL without embedded credentials.")

        self.base_url = base_url.rstrip("/")
        self.request_timeout_seconds = request_timeout_seconds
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

    async def embed(
        self,
        *,
        model: str,
        texts: Sequence[str],
        batch_size: int,
        expected_dimension: int,
    ) -> list[list[float]]:
        if batch_size <= 0:
            raise ValueError("batch_size must be greater than zero.")
        if expected_dimension <= 0:
            raise ValueError("expected_dimension must be greater than zero.")
        if not texts:
            return []

        vectors: list[list[float]] = []
        for offset in range(0, len(texts), batch_size):
            batch = texts[offset : offset + batch_size]
            payload = await self._request_json(
                {
                    "model": model,
                    "input": list(batch),
                    "truncate": False,
                    "keep_alive": settings.llm_keep_alive,
                }
            )
            embeddings = payload.get("embeddings")
            if not isinstance(embeddings, list) or len(embeddings) != len(batch):
                raise LLMBadResponseError()
            vectors.extend(_validated_vector(vector, expected_dimension) for vector in embeddings)
        return vectors

    async def _request_json(self, body: dict[str, object]) -> dict[str, object]:
        try:
            async with asyncio.timeout(self.request_timeout_seconds):
                response = await self.client.post(f"{self.base_url}/api/embed", json=body)
        except (TimeoutError, httpx.TimeoutException):
            raise LLMTimeoutError() from None
        except httpx.HTTPError:
            # Do not expose exception text: it may contain request URL details.
            raise LLMUnavailableError(retryable=True) from None

        if response.status_code >= 500:
            raise LLMUnavailableError(retryable=True)
        try:
            payload = response.json()
        except ValueError:
            if response.status_code == 404:
                raise LLMUnavailableError() from None
            raise LLMBadResponseError() from None

        if response.status_code == 404:
            # Ollama reports missing models with 404; do not expose its body.
            raise LLMUnavailableError()
        if response.status_code == 429:
            raise LLMUnavailableError()
        if response.status_code >= 400 or 300 <= response.status_code < 400:
            raise LLMBadResponseError()
        if not isinstance(payload, dict):
            raise LLMBadResponseError()
        if payload.get("error"):
            error_text = str(payload["error"]).lower()
            if "not found" in error_text or "not installed" in error_text:
                raise LLMUnavailableError()
            raise LLMBadResponseError()
        return payload

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()


def _validated_vector(value: object, expected_dimension: int) -> list[float]:
    if not isinstance(value, list) or len(value) != expected_dimension:
        raise LLMBadResponseError()
    converted: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise LLMBadResponseError()
        try:
            numeric = float(item)
        except (OverflowError, ValueError):
            raise LLMBadResponseError() from None
        if not math.isfinite(numeric):
            raise LLMBadResponseError()
        converted.append(numeric)
    return converted
