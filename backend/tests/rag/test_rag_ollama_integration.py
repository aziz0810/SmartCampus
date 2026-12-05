import asyncio
import os

import httpx
import pytest

from app.config import settings
from app.rag.embeddings import OllamaEmbeddingProvider


@pytest.mark.integration
def test_configured_ollama_embedding_model_returns_expected_dimension_when_opted_in():
    if os.getenv("RUN_OLLAMA_INTEGRATION") != "1":
        pytest.skip("Set RUN_OLLAMA_INTEGRATION=1 to opt into a real local embedding call.")

    try:
        tags_response = httpx.get(f"{settings.llm_base_url.rstrip('/')}/api/tags", timeout=3)
        tags_response.raise_for_status()
        installed = {item.get("name") for item in tags_response.json().get("models", [])}
    except (httpx.HTTPError, ValueError):
        pytest.skip("Local Ollama is not reachable.")

    installed_model = settings.embedding_model in installed or (
        ":" not in settings.embedding_model
        and f"{settings.embedding_model}:latest" in installed
    )
    if not installed_model:
        pytest.skip("The configured embedding model is not installed in local Ollama.")

    async def run() -> None:
        provider = OllamaEmbeddingProvider(
            settings.llm_base_url,
            connect_timeout_seconds=settings.llm_connect_timeout_seconds,
            request_timeout_seconds=settings.llm_timeout_seconds,
        )
        try:
            vectors = await provider.embed(
                model=settings.embedding_model,
                texts=["SmartCampus embeddings de test."],
                batch_size=1,
                expected_dimension=settings.embedding_dimension,
            )
            assert len(vectors) == 1
            assert len(vectors[0]) == settings.embedding_dimension
        finally:
            await provider.close()

    asyncio.run(run())
