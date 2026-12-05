import asyncio
from types import SimpleNamespace

import pytest

from app.llm.base import LLMBadResponseError
from app.rag import pipeline
from app.rag.types import ExtractedPage


class FakeEmbeddingProvider:
    def __init__(self, vectors):
        self.vectors = vectors
        self.call = None

    async def embed(self, *, model, texts, batch_size, expected_dimension):
        self.call = (model, list(texts), batch_size, expected_dimension)
        if isinstance(self.vectors, Exception):
            raise self.vectors
        return self.vectors


def test_embed_document_version_returns_chunks_and_vectors_with_metadata(monkeypatch):
    monkeypatch.setattr(
        pipeline,
        "settings",
        SimpleNamespace(
            chunk_size=80,
            chunk_overlap=10,
            embedding_model="bge-m3",
            embedding_batch_size=4,
            embedding_dimension=1024,
        ),
    )
    provider = FakeEmbeddingProvider([[0.1] * 1024])

    result = asyncio.run(
        pipeline.embed_document_version(
            17,
            [ExtractedPage("Programme général.", page_number=2, section="Licence")],
            provider,
        )
    )

    assert provider.call == ("bge-m3", ["Programme général."], 4, 1024)
    assert len(result) == 1
    assert result[0].chunk.document_version_id == 17
    assert result[0].chunk.page_number == 2
    assert result[0].chunk.section == "Licence"
    assert len(result[0].embedding) == 1024
    assert result[0].embedding[0] == 0.1
    assert result[0].model == "bge-m3"


def test_embed_document_version_rejects_invalid_provider_output(monkeypatch):
    monkeypatch.setattr(
        pipeline,
        "settings",
        SimpleNamespace(
            chunk_size=80,
            chunk_overlap=10,
            embedding_model="bge-m3",
            embedding_batch_size=4,
            embedding_dimension=2,
        ),
    )
    provider = FakeEmbeddingProvider([[1.0]])

    with pytest.raises(LLMBadResponseError):
        asyncio.run(
            pipeline.embed_document_version(
                17, [ExtractedPage("text")], provider
            )
        )


def test_empty_pages_do_not_call_the_provider(monkeypatch):
    monkeypatch.setattr(
        pipeline,
        "settings",
        SimpleNamespace(
            chunk_size=80,
            chunk_overlap=10,
            embedding_model="bge-m3",
            embedding_batch_size=4,
            embedding_dimension=2,
        ),
    )
    provider = FakeEmbeddingProvider([])

    assert asyncio.run(pipeline.embed_document_version(17, [ExtractedPage(" ")], provider)) == []
    assert provider.call is None
