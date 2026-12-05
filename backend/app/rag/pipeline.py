from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from app.config import settings
from app.llm.base import LLMBadResponseError
from app.rag.chunker import chunk_pages
from app.rag.embeddings import EmbeddingProvider
from app.rag.types import EmbeddedChunk, ExtractedPage


async def embed_document_version(
    document_version_id: int,
    pages: Iterable[ExtractedPage],
    provider: EmbeddingProvider,
) -> list[EmbeddedChunk]:
    """Chunk and embed one version; failures never return a partial result."""
    chunks = chunk_pages(
        document_version_id,
        pages,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    if not chunks:
        return []

    vectors = await provider.embed(
        model=settings.embedding_model,
        texts=[chunk.text for chunk in chunks],
        batch_size=settings.embedding_batch_size,
        expected_dimension=settings.embedding_dimension,
    )
    if (
        not isinstance(vectors, Sequence)
        or isinstance(vectors, (str, bytes))
        or len(vectors) != len(chunks)
    ):
        raise LLMBadResponseError()

    results: list[EmbeddedChunk] = []
    for chunk, vector in zip(chunks, vectors, strict=True):
        if not isinstance(vector, Sequence) or isinstance(vector, (str, bytes)):
            raise LLMBadResponseError()
        if len(vector) != settings.embedding_dimension:
            raise LLMBadResponseError()
        converted: list[float] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise LLMBadResponseError()
            try:
                numeric = float(value)
            except (OverflowError, ValueError):
                raise LLMBadResponseError() from None
            if not math.isfinite(numeric):
                raise LLMBadResponseError()
            converted.append(numeric)
        results.append(
            EmbeddedChunk(
                chunk=chunk,
                embedding=tuple(converted),
                model=settings.embedding_model,
            )
        )
    return results
