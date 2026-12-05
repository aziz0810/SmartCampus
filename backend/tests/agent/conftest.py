"""Fixtures for agentic tool selection, security guard, and catalog integration tests."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.agent.security import tool_rate_limiter
from app.db import get_db
from app.llm.base import ProviderReply, TokenUsage
from app.llm.router import get_chat_service
from app.llm.service import ChatService
from app.main import app
from tests.models.pg_helpers import connect_or_skip


class ScriptedAgentProvider:
    """Returns scripted responses turn-by-turn and records every LLM message batch."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    async def chat(self, *, messages, **_kwargs):
        self.calls.append([dict(m) for m in messages])
        text = self._responses.pop(0) if self._responses else "Réponse par défaut."
        return ProviderReply(text, TokenUsage(20, 15))

    async def available_models(self, models):
        return {m: True for m in models}

    async def warmup(self, **_kwargs):
        return None

    async def close(self):
        return None


@pytest.fixture(scope="module")
def pg_engine():
    engine = connect_or_skip()
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(pg_engine) -> Iterator[Session]:
    connection = pg_engine.connect()
    transaction = connection.begin()
    db = Session(bind=connection, join_transaction_mode="create_savepoint")
    tool_rate_limiter.reset()
    try:
        yield db
    finally:
        tool_rate_limiter.reset()
        db.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def make_agent_client(db_session: Session):
    clients: list[TestClient] = []
    patcher = patch("app.lifespan.purge_expired_visitor_sessions")
    patcher.start()

    def create(responses: list[str]) -> tuple[TestClient, ScriptedAgentProvider]:
        provider = ScriptedAgentProvider(responses)
        service = ChatService(
            provider=provider,
            system_prompt="Assistant SmartCampus AI.",
            model="qwen3:8b",
            temperature=0.2,
            max_output_tokens=512,
            keep_alive="10m",
            retry_backoff_seconds=0,
        )
        app.dependency_overrides[get_db] = lambda: db_session
        app.dependency_overrides[get_chat_service] = lambda: service
        client = TestClient(app)
        clients.append(client)
        return client, provider

    yield create
    for client in clients:
        client.close()
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_chat_service, None)
    patcher.stop()
