from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class LLMError(Exception):
    """Base class for errors safe to map to public API responses."""


class LLMUnavailableError(LLMError):
    def __init__(self, *, retryable: bool = False) -> None:
        super().__init__("LLM provider unavailable")
        self.retryable = retryable


class LLMTimeoutError(LLMError):
    pass


class LLMBadResponseError(LLMError):
    pass


class LLMRateLimitError(LLMError):
    pass


class LLMContextLimitError(LLMError):
    """Required context exceeded the configured model input budget."""


@dataclass(frozen=True, slots=True)
class TokenUsage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ProviderReply:
    text: str
    usage: TokenUsage


@dataclass(frozen=True, slots=True)
class ChatReply:
    text: str
    model: str
    provider: str
    usage: TokenUsage


class ChatProvider(Protocol):
    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_output_tokens: int,
        keep_alive: str,
    ) -> ProviderReply: ...

    async def available_models(self, models: list[str]) -> dict[str, bool]: ...

    async def warmup(self, *, model: str, keep_alive: str) -> None: ...

    async def close(self) -> None: ...
