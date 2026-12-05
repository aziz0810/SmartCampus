import asyncio
import json
from functools import wraps

import httpx
import pytest

from app.llm.base import LLMBadResponseError, LLMTimeoutError, LLMUnavailableError
from app.rag.embeddings import OllamaEmbeddingProvider


def async_test(function):
    @wraps(function)
    def run(*args, **kwargs):
        return asyncio.run(function(*args, **kwargs))

    return run


@async_test
async def test_embed_posts_non_truncating_batches_and_returns_vectors_in_order():
    requests: list[dict[str, object]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        inputs = requests[-1]["input"]
        return httpx.Response(
            200,
            json={"embeddings": [[float(index), 0.5] for index, _ in enumerate(inputs)]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaEmbeddingProvider("http://ollama.test", client=client)
    try:
        vectors = await provider.embed(
            model="bge-m3",
            texts=["un", "deux", "trois"],
            batch_size=2,
            expected_dimension=2,
        )
    finally:
        await client.aclose()

    assert [request["input"] for request in requests] == [["un", "deux"], ["trois"]]
    assert all(request["truncate"] is False for request in requests)
    assert all(request["model"] == "bge-m3" for request in requests)
    assert vectors == [[0.0, 0.5], [1.0, 0.5], [0.0, 0.5]]


@async_test
async def test_embedding_timeout_uses_shared_llm_timeout_error():
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.05)
        return httpx.Response(200, json={"embeddings": [[0.0]]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaEmbeddingProvider(
        "http://ollama.test", client=client, request_timeout_seconds=0.001
    )
    try:
        with pytest.raises(LLMTimeoutError):
            await provider.embed(
                model="bge-m3", texts=["text"], batch_size=1, expected_dimension=1
            )
    finally:
        await client.aclose()


@async_test
async def test_missing_model_is_unavailable_without_leaking_upstream_error():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model bge-m3 not found; pull it first"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaEmbeddingProvider("http://ollama.test", client=client)
    try:
        with pytest.raises(LLMUnavailableError) as exc_info:
            await provider.embed(
                model="bge-m3", texts=["text"], batch_size=1, expected_dimension=1
            )
    finally:
        await client.aclose()
    assert "pull it first" not in str(exc_info.value)


@async_test
async def test_wrong_vector_count_and_dimension_are_bad_responses():
    async def wrong_count(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [[1.0, 2.0]]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(wrong_count))
    provider = OllamaEmbeddingProvider("http://ollama.test", client=client)
    try:
        with pytest.raises(LLMBadResponseError):
            await provider.embed(
                model="bge-m3", texts=["one", "two"], batch_size=2, expected_dimension=2
            )
    finally:
        await client.aclose()

    async def wrong_dimension(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [[1.0]]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(wrong_dimension))
    provider = OllamaEmbeddingProvider("http://ollama.test", client=client)
    try:
        with pytest.raises(LLMBadResponseError):
            await provider.embed(
                model="bge-m3", texts=["one"], batch_size=1, expected_dimension=2
            )
    finally:
        await client.aclose()


@async_test
async def test_failed_later_batch_never_returns_a_partial_result():
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 2:
            return httpx.Response(503, json={"error": "private detail"})
        return httpx.Response(200, json={"embeddings": [[1.0]]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaEmbeddingProvider("http://ollama.test", client=client)
    try:
        with pytest.raises(LLMUnavailableError) as exc_info:
            await provider.embed(
                model="bge-m3", texts=["one", "two"], batch_size=1, expected_dimension=1
            )
    finally:
        await client.aclose()
    assert exc_info.value.retryable is True
    assert "private detail" not in str(exc_info.value)


def test_provider_rejects_unsafe_base_urls_without_echoing_credentials():
    with pytest.raises(ValueError) as exc_info:
        OllamaEmbeddingProvider("http://private-user:private-password@ollama.test")
    assert "private-user" not in str(exc_info.value)
    assert "private-password" not in str(exc_info.value)
