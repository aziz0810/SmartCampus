import asyncio
from functools import wraps

import pytest

from app.llm.base import (
    LLMBadResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
    ProviderReply,
    TokenUsage,
)
from app.llm.schemas import ChatTurn
from app.llm.service import ChatService


def async_test(function):
    @wraps(function)
    def run(*args, **kwargs):
        return asyncio.run(function(*args, **kwargs))
    return run


class FakeProvider:
    def __init__(self, outcomes=None):
        self.outcomes = outcomes or {}
        self.calls = []

    async def chat(self, **kwargs):
        model = kwargs["model"]
        self.calls.append(kwargs)
        outcomes = self.outcomes.setdefault(model, [])
        outcome = outcomes.pop(0) if outcomes else ProviderReply("answer", TokenUsage(2, 1))
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    async def available_models(self, models):
        return {model: True for model in models}

    async def warmup(self, *, model, keep_alive):
        return None

    async def close(self):
        return None


def _service(provider, **overrides):
    options = {
        "provider": provider,
        "system_prompt": "trusted system prompt",
        "primary_model": "qwen3:8b",
        "fallback_model": "aya",
        "temperature": 0.2,
        "max_output_tokens": 512,
        "keep_alive": "10m",
        "max_retries": 1,
        "retry_backoff_seconds": 0,
        "concurrency_limit": 2,
        "queue_timeout_seconds": 0.01,
    }
    options.update(overrides)
    return ChatService(**options)


def test_messages_keep_system_first_history_order_and_unmodified_unicode():
    service = _service(FakeProvider())
    history = [
        ChatTurn(role="user", content="شنوة تحب تقرا؟"),
        ChatTurn(role="assistant", content="Nheb naaref el options."),
    ]
    messages = service.build_messages(
        message="merci",
        history=history,
        language_hint="arabizi",
    )
    assert messages == [
        {"role": "system", "content": "trusted system prompt\nPreferred reply language/style: arabizi."},
        {"role": "user", "content": "شنوة تحب تقرا؟"},
        {"role": "assistant", "content": "Nheb naaref el options."},
        {"role": "user", "content": "merci"},
    ]


@async_test
async def test_primary_retries_one_server_failure_then_falls_back_and_strips_thinking():
    provider = FakeProvider({
        "qwen3:8b": [
            LLMUnavailableError(retryable=True),
            LLMUnavailableError(retryable=True),
        ],
        "aya": [ProviderReply("<think>hidden reasoning</think>Réponse utile", TokenUsage(9, 4))],
    })
    service = _service(provider)
    messages = service.build_messages(message="Q?", history=[], language_hint=None)

    result = await service.chat(messages=messages, client_key="test-client")

    assert result.model == "aya"
    assert result.text == "Réponse utile"
    assert result.usage == TokenUsage(9, 4)
    assert [call["model"] for call in provider.calls] == ["qwen3:8b", "qwen3:8b", "aya"]


@async_test
async def test_missing_primary_falls_back_without_retry_but_timeout_does_not():
    provider = FakeProvider({
        "qwen3:8b": [LLMUnavailableError()],
        "aya": [ProviderReply("fallback", TokenUsage())],
    })
    result = await _service(provider).chat(
        messages=[{"role": "user", "content": "Q?"}], client_key="client"
    )
    assert result.model == "aya"
    assert [call["model"] for call in provider.calls] == ["qwen3:8b", "aya"]

    timeout_provider = FakeProvider({"qwen3:8b": [LLMTimeoutError()]})
    with pytest.raises(LLMTimeoutError):
        await _service(timeout_provider).chat(
            messages=[{"role": "user", "content": "Q?"}], client_key="client"
        )
    assert [call["model"] for call in timeout_provider.calls] == ["qwen3:8b"]


@async_test
async def test_four_x_or_bad_response_does_not_trigger_fallback():
    provider = FakeProvider({"qwen3:8b": [LLMUnavailableError(fallback_allowed=False)]})
    with pytest.raises(LLMUnavailableError):
        await _service(provider).chat(
            messages=[{"role": "user", "content": "Q?"}], client_key="client"
        )
    assert [call["model"] for call in provider.calls] == ["qwen3:8b"]

    bad_provider = FakeProvider({"qwen3:8b": [LLMBadResponseError()]})
    with pytest.raises(LLMBadResponseError):
        await _service(bad_provider).chat(
            messages=[{"role": "user", "content": "Q?"}], client_key="client"
        )
    assert [call["model"] for call in bad_provider.calls] == ["qwen3:8b"]


@async_test
async def test_rate_limit_and_busy_queue_return_typed_limit_error():
    rate_limited = _service(FakeProvider(), rate_limit_per_minute=1)
    await rate_limited.chat(messages=[], client_key="client")
    with pytest.raises(LLMRateLimitError):
        await rate_limited.chat(messages=[], client_key="client")

    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingProvider(FakeProvider):
        async def chat(self, **kwargs):
            self.calls.append(kwargs)
            started.set()
            await release.wait()
            return ProviderReply("ok", TokenUsage())

    provider = BlockingProvider()
    service = _service(provider, concurrency_limit=1, queue_timeout_seconds=0.001)
    first = asyncio.create_task(service.chat(messages=[], client_key="first"))
    await started.wait()
    with pytest.raises(LLMRateLimitError):
        await service.chat(messages=[], client_key="second")
    release.set()
    await first
