from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import Sequence

from app.llm.base import (
    ChatProvider,
    ChatReply,
    LLMBadResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
    ProviderReply,
    TokenUsage,
)
from app.llm.schemas import ChatTurn


_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*?</think\s*>", flags=re.IGNORECASE | re.DOTALL)


class ChatService:
    def __init__(
        self,
        *,
        provider: ChatProvider,
        system_prompt: str,
        primary_model: str,
        fallback_model: str | None,
        temperature: float,
        max_output_tokens: int,
        keep_alive: str,
        max_retries: int = 1,
        retry_backoff_seconds: float = 0.25,
        concurrency_limit: int = 2,
        queue_timeout_seconds: float = 2.0,
        rate_limit_per_minute: int = 0,
    ) -> None:
        self.provider = provider
        self.system_prompt = system_prompt.strip()
        self.primary_model = primary_model
        self.fallback_model = fallback_model if fallback_model != primary_model else None
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.keep_alive = keep_alive
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.queue_timeout_seconds = queue_timeout_seconds
        self._slots = asyncio.Semaphore(concurrency_limit)
        self._rate_limit_per_minute = rate_limit_per_minute
        self._requests_by_client: dict[str, deque[float]] = {}

    @property
    def model_chain(self) -> tuple[str, ...]:
        return (self.primary_model, self.fallback_model) if self.fallback_model else (self.primary_model,)

    def build_messages(
        self,
        *,
        message: str,
        history: Sequence[ChatTurn],
        language_hint: str | None,
    ) -> list[dict[str, str]]:
        system = self.system_prompt
        if language_hint:
            # Only values from the API's Literal allowlist reach this instruction.
            system += f"\nPreferred reply language/style: {language_hint}."
        return [
            {"role": "system", "content": system},
            *({"role": turn.role, "content": turn.content} for turn in history),
            {"role": "user", "content": message},
        ]

    async def chat(
        self,
        *,
        messages: list[dict[str, str]],
        client_key: str,
    ) -> ChatReply:
        self._check_rate_limit(client_key)
        try:
            await asyncio.wait_for(self._slots.acquire(), timeout=self.queue_timeout_seconds)
        except TimeoutError:
            raise LLMRateLimitError() from None

        try:
            unavailable: LLMUnavailableError | None = None
            for model in self.model_chain:
                try:
                    response = await self._chat_model(model, messages)
                    answer = _strip_thinking(response.text)
                    if not answer:
                        raise LLMBadResponseError()
                    return ChatReply(
                        text=answer,
                        model=model,
                        provider="ollama",
                        usage=response.usage,
                    )
                except LLMTimeoutError:
                    # Do not double a caller's wait with a retry or fallback.
                    raise
                except LLMBadResponseError:
                    # Malformed/empty output is a model response error, not an
                    # availability signal. Do not hide it by silently switching.
                    raise
                except LLMUnavailableError as exc:
                    unavailable = exc
                    if not exc.fallback_allowed:
                        raise
                    if model == self.model_chain[-1]:
                        raise
            raise unavailable or LLMUnavailableError()
        finally:
            self._slots.release()

    async def _chat_model(self, model: str, messages: list[dict[str, str]]) -> ProviderReply:
        attempt = 0
        while True:
            try:
                return await self.provider.chat(
                    model=model,
                    messages=messages,
                    temperature=self.temperature,
                    max_output_tokens=self.max_output_tokens,
                    keep_alive=self.keep_alive,
                )
            except LLMUnavailableError as exc:
                if not exc.retryable or attempt >= self.max_retries:
                    raise
                attempt += 1
                await asyncio.sleep(self.retry_backoff_seconds * attempt)

    def _check_rate_limit(self, client_key: str) -> None:
        limit = self._rate_limit_per_minute
        if limit <= 0:
            return
        now = time.monotonic()
        cutoff = now - 60.0
        if len(self._requests_by_client) > 4096:
            for key in list(self._requests_by_client):
                events = self._requests_by_client[key]
                while events and events[0] <= cutoff:
                    events.popleft()
                if not events:
                    del self._requests_by_client[key]
        if client_key not in self._requests_by_client and len(self._requests_by_client) >= 8192:
            self._requests_by_client.pop(next(iter(self._requests_by_client)))
        events = self._requests_by_client.setdefault(client_key, deque())
        while events and events[0] <= cutoff:
            events.popleft()
        if len(events) >= limit:
            raise LLMRateLimitError()
        events.append(now)


def _strip_thinking(text: str) -> str:
    answer = _THINK_BLOCK.sub("", text)
    if "<think" in answer.lower() and "</think>" not in answer.lower():
        answer = answer[: answer.lower().find("<think")]
    return answer.strip()
