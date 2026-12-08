"""Factories for RAG providers shared over the application lifespan."""

from app.config import Settings, settings
from app.rag.embeddings import OllamaEmbeddingProvider


def create_embedding_provider(config: Settings = settings) -> OllamaEmbeddingProvider:
    return OllamaEmbeddingProvider(
        config.llm_base_url,
        connect_timeout_seconds=config.llm_connect_timeout_seconds,
        request_timeout_seconds=config.llm_timeout_seconds,
    )
