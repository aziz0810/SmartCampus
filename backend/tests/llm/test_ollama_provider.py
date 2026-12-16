import asyncio
import asyncio
from functools import wraps
import json

import httpx
import pytest

from app.llm.base import LLMBadResponseError, LLMTimeoutError, LLMUnavailableError
from app.llm.ollama import OllamaChatProvider


def async_test(function):
    @wraps(function)
    def run(*args, **kwargs):
        return asyncio.run(function(*args, **kwargs))
    return run


@async_test
async def test_chat_uses_non_streaming_ollama_payload_and_disables_qwen_thinking():
    seen = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "message": {"role": "assistant", "content": "réponse"},
            "prompt_eval_count": 12,
            "eval_count": 3,
        })

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaChatProvider("http://ollama.test", client=client)
    try:
        result = await provider.chat(
            model="qwen3:8b",
            messages=[{"role": "user", "content": "Bonjour"}],
            temperature=0.2,
            max_output_tokens=128,
            keep_alive="10m",
        )
    finally:
        await client.aclose()

    assert seen["path"] == "/api/chat"
    assert seen["body"]["stream"] is False
    assert seen["body"]["think"] is False
    assert seen["body"]["messages"][0]["content"] == "Bonjour"
    assert seen["body"]["options"] == {"temperature": 0.2, "num_predict": 128}
    assert result.text == "réponse"
    assert result.usage.prompt_tokens == 12
    assert result.usage.completion_tokens == 3


@async_test
async def test_context_window_is_sent_on_chat_and_warmup_and_covers_the_qwen3_family():
    bodies = []

    async def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "ok"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaChatProvider("http://ollama.test", context_tokens=8192, client=client)
    try:
        await provider.chat(
            model="qwen3.5:4b",
            messages=[{"role": "user", "content": "Bonjour"}],
            temperature=0.2,
            max_output_tokens=128,
            keep_alive="10m",
        )
        await provider.warmup(model="qwen3.5:4b", keep_alive="10m")
    finally:
        await client.aclose()

    assert [body["options"]["num_ctx"] for body in bodies] == [8192, 8192]
    assert all(body["think"] is False for body in bodies)


@async_test
async def test_aya_request_omits_qwen_specific_think_parameter():
    seen = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "hello"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaChatProvider("http://ollama.test", client=client)
    try:
        await provider.chat(
            model="aya",
            messages=[{"role": "user", "content": "Hi"}],
            temperature=0.2,
            max_output_tokens=32,
            keep_alive="10m",
        )
    finally:
        await client.aclose()
    assert "think" not in seen


@async_test
async def test_missing_model_is_unavailable_without_leaking_upstream_body():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model 'aya' not found; pull it first"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaChatProvider("http://ollama.test", client=client)
    try:
        with pytest.raises(LLMUnavailableError) as exc_info:
            await provider.available_models(["aya"])
    finally:
        await client.aclose()
    assert "pull it first" not in str(exc_info.value)


@async_test
async def test_missing_chat_model_is_unavailable_and_server_errors_are_retryable():
    async def missing_model(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model 'qwen3:8b' not found"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(missing_model))
    provider = OllamaChatProvider("http://ollama.test", client=client)
    try:
        with pytest.raises(LLMUnavailableError) as missing:
            await provider.chat(
                model="qwen3:8b",
                messages=[{"role": "user", "content": "Hi"}],
                temperature=0.2,
                max_output_tokens=10,
                keep_alive="10m",
            )
    finally:
        await client.aclose()
    assert missing.value.retryable is False

    server = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(500, json={"error": "private backend details"})
    ))
    provider = OllamaChatProvider("http://ollama.test", client=server)
    try:
        with pytest.raises(LLMUnavailableError) as failure:
            await provider.available_models(["aya"])
    finally:
        await server.aclose()
    assert failure.value.retryable is True
    assert "private backend details" not in str(failure.value)


@async_test
async def test_connection_errors_and_timeouts_are_typed():
    def connection_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret user:pass in upstream url", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(connection_error))
    provider = OllamaChatProvider("http://ollama.test", client=client)
    try:
        with pytest.raises(LLMUnavailableError) as exc_info:
            await provider.available_models(["qwen3:8b"])
    finally:
        await client.aclose()
    assert "user:pass" not in str(exc_info.value)

    async def slow_response(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.1)
        return httpx.Response(200, json={"models": []})

    slow_client = httpx.AsyncClient(transport=httpx.MockTransport(slow_response))
    timed_provider = OllamaChatProvider(
        "http://ollama.test", client=slow_client, request_timeout_seconds=0.001
    )
    try:
        with pytest.raises(LLMTimeoutError):
            await timed_provider.available_models(["qwen3:8b"])
    finally:
        await slow_client.aclose()


@async_test
async def test_malformed_or_empty_model_output_is_bad_response():
    for payload in ({"message": {"content": "  "}}, {"message": {"role": "assistant"}}):
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request, p=payload: httpx.Response(200, json=p))
        )
        provider = OllamaChatProvider("http://ollama.test", client=client)
        try:
            with pytest.raises(LLMBadResponseError):
                await provider.chat(
                    model="aya",
                    messages=[{"role": "user", "content": "Hi"}],
                    temperature=0.2,
                    max_output_tokens=10,
                    keep_alive="10m",
                )
        finally:
            await client.aclose()


@async_test
async def test_available_models_accepts_latest_alias_only_when_tag_is_omitted():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"models": [{"name": "aya:latest"}, {"name": "qwen3:latest"}]})
    ))
    provider = OllamaChatProvider("http://ollama.test", client=client)
    try:
        available = await provider.available_models(["aya", "qwen3:8b", "qwen3"])
    finally:
        await client.aclose()
    assert available == {"aya": True, "qwen3:8b": False, "qwen3": True}


def test_provider_rejects_credentials_embedded_in_base_url_without_echoing_them():
    with pytest.raises(ValueError) as exc_info:
        OllamaChatProvider("http://private-user:private-password@ollama.test")
    assert "private-user" not in str(exc_info.value)
    assert "private-password" not in str(exc_info.value)
