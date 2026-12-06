from __future__ import annotations

import asyncio

import pytest

from app.llm.base import LLMUnavailableError
from app.rag import search


class FakeSession:
    def __init__(self, *, has_candidates: bool) -> None:
        self.has_candidates = has_candidates

    def scalar(self, statement):
        return self.has_candidates


class FakeEmbeddingProvider:
    def __init__(self, result=None, error: Exception | None = None) -> None:
        self.result = result if result is not None else [[1.0] * 1024]
        self.error = error
        self.call = None

    async def embed(self, *, model, texts, batch_size, expected_dimension):
        self.call = (model, list(texts), batch_size, expected_dimension)
        if self.error is not None:
            raise self.error
        return self.result


@pytest.mark.parametrize("query", ["", " \t\n"])
def test_blank_query_is_rejected_before_database_or_embedding(query):
    provider = FakeEmbeddingProvider()
    with pytest.raises(ValueError, match="blank"):
        asyncio.run(search.search_passages(FakeSession(has_candidates=False), provider, query))
    assert provider.call is None


def test_query_over_limit_is_rejected_before_embedding():
    provider = FakeEmbeddingProvider()
    query = "x" * (search.MAX_QUERY_CHARACTERS + 1)

    with pytest.raises(ValueError, match="4000 characters"):
        asyncio.run(
            search.search_passages(FakeSession(has_candidates=False), provider, query)
        )

    assert provider.call is None


@pytest.mark.parametrize("top_k", [0, -1, 51, True])
def test_invalid_top_k_is_rejected(top_k):
    with pytest.raises(ValueError, match="top_k"):
        asyncio.run(
            search.search_passages(
                FakeSession(has_candidates=False), FakeEmbeddingProvider(), "tuition", top_k=top_k
            )
        )


@pytest.mark.parametrize("min_score", [-1.01, 1.01, float("nan"), float("inf"), True])
def test_invalid_min_score_is_rejected(min_score):
    with pytest.raises(ValueError, match="min_score"):
        asyncio.run(
            search.search_passages(
                FakeSession(has_candidates=False),
                FakeEmbeddingProvider(),
                "tuition",
                min_score=min_score,
            )
        )


def test_empty_index_returns_without_calling_embedding_provider():
    provider = FakeEmbeddingProvider(error=LLMUnavailableError())

    result = asyncio.run(
        search.search_passages(
            FakeSession(has_candidates=False),
            provider,
            "frais de scolarité",
            institution_code="NO-DOCUMENTS",
        )
    )

    assert result == []
    assert provider.call is None


def test_embedding_service_errors_are_propagated_without_details():
    session = FakeSession(has_candidates=True)
    provider = FakeEmbeddingProvider(error=LLMUnavailableError(retryable=True))

    with pytest.raises(LLMUnavailableError) as exc_info:
        asyncio.run(search.search_passages(session, provider, "frais de scolarité"))

    assert exc_info.value.retryable is True
    assert "upstream" not in str(exc_info.value)
    assert provider.call == ("bge-m3", ["frais de scolarité"], 1, 1024)
