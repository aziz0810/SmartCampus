"""SA-38: multi-turn dialogue with the LLM through the visitor session memory (SA-37).

The model is replaced by a fake provider, so these tests check what the
backend sends to it turn after turn and what it stores, without Ollama.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from unittest.mock import patch

os.environ.setdefault("APP_DB_NAME", "test_db")
os.environ.setdefault("APP_DB_USER", "test_user")
os.environ.setdefault("APP_DB_PASSWORD", "test_password")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import get_db
from app.llm.base import LLMUnavailableError, ProviderReply, TokenUsage
from app.llm.router import get_chat_service
from app.llm.service import ChatService
from app.main import app
from app.models.base import Base
from app.models.visitor import VisitorMessage, VisitorSession

SYSTEM_PROMPT = "trusted system instructions"


class ScriptedProvider:
    """Answers with a numbered reply and records every request it receives."""

    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.calls: list[list[dict[str, str]]] = []

    async def chat(self, *, messages, **_kwargs):
        self.calls.append([dict(m) for m in messages])
        if self.error is not None:
            raise self.error
        return ProviderReply(f"Réponse {len(self.calls)}", TokenUsage(10, 5))

    async def available_models(self, models):
        return {model: True for model in models}

    async def warmup(self, *, model, keep_alive):
        return None

    async def close(self):
        return None


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine, tables=[VisitorSession.__table__, VisitorMessage.__table__])
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture
def make_client(db):
    clients: list[TestClient] = []
    patcher = patch("app.lifespan.purge_expired_visitor_sessions")
    patcher.start()

    def create(provider: ScriptedProvider) -> TestClient:
        service = ChatService(
            provider=provider,
            system_prompt=SYSTEM_PROMPT,
            primary_model="qwen3:8b",
            fallback_model=None,
            temperature=0.2,
            max_output_tokens=512,
            keep_alive="10m",
            retry_backoff_seconds=0,
        )
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_chat_service] = lambda: service
        client = TestClient(app)
        clients.append(client)
        return client

    yield create
    for client in clients:
        client.close()
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_chat_service, None)
    patcher.stop()


def _start(client: TestClient) -> tuple[str, dict[str, str], dict]:
    created = client.post("/api/visitor-sessions").json()
    return created["session_id"], {"Authorization": f"Bearer {created['access_token']}"}, created


def _chat(client, session_id, headers, message, **extra):
    return client.post(
        f"/api/visitor-sessions/{session_id}/chat",
        headers=headers,
        json={"message": message, **extra},
    )


def test_second_turn_sends_first_exchange_as_history(make_client):
    provider = ScriptedProvider()
    client = make_client(provider)
    session_id, headers, created = _start(client)

    first = _chat(client, session_id, headers, "3asslema, nheb el maths")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["assistant_message"]["content"] == "Réponse 1"
    assert body["assistant_message"]["role"] == "assistant"
    assert body["grounded"] is False
    # Only the visitor's own messages count towards the quota.
    assert body["messages_remaining"] == created["message_limit"] - 1

    second = _chat(client, session_id, headers, "Prépa wala licence ?")
    assert second.status_code == 200
    assert second.json()["messages_remaining"] == created["message_limit"] - 2

    assert provider.calls[0] == [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "3asslema, nheb el maths"},
    ]
    assert provider.calls[1] == [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "3asslema, nheb el maths"},
        {"role": "assistant", "content": "Réponse 1"},
        {"role": "user", "content": "Prépa wala licence ?"},
    ]

    stored = client.get(f"/api/visitor-sessions/{session_id}/messages", headers=headers).json()
    assert [(m["role"], m["content"]) for m in stored] == [
        ("user", "3asslema, nheb el maths"),
        ("assistant", "Réponse 1"),
        ("user", "Prépa wala licence ?"),
        ("assistant", "Réponse 2"),
    ]


def test_history_is_limited_to_the_memory_window(make_client):
    provider = ScriptedProvider()
    client = make_client(provider)
    session_id, headers, _ = _start(client)

    with patch("app.services.visitor_sessions.settings.visitor_memory_max_messages", 2):
        for text in ("Q1", "Q2", "Q3"):
            assert _chat(client, session_id, headers, text).status_code == 200

    # Before Q3 the memory only kept the last two messages: Q2 and its reply.
    assert provider.calls[2][1:] == [
        {"role": "user", "content": "Q2"},
        {"role": "assistant", "content": "Réponse 2"},
        {"role": "user", "content": "Q3"},
    ]


def test_language_hint_reaches_the_system_prompt(make_client):
    provider = ScriptedProvider()
    client = make_client(provider)
    session_id, headers, _ = _start(client)
    assert _chat(client, session_id, headers, "chnowa el prix ?", language_hint="arabizi").status_code == 200
    assert provider.calls[0][0]["content"].endswith("Preferred reply language/style: arabizi.")


def test_model_failure_keeps_the_visitor_message(make_client):
    provider = ScriptedProvider(error=LLMUnavailableError())
    client = make_client(provider)
    session_id, headers, _ = _start(client)

    response = _chat(client, session_id, headers, "Bonjour")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_unavailable"

    stored = client.get(f"/api/visitor-sessions/{session_id}/messages", headers=headers).json()
    assert [(m["role"], m["content"]) for m in stored] == [("user", "Bonjour")]


def test_invalid_token_and_quota_never_reach_the_model(make_client):
    provider = ScriptedProvider()
    client = make_client(provider)
    session_id, headers, _ = _start(client)

    assert _chat(client, session_id, {"Authorization": "Bearer faux"}, "Salut").status_code == 401
    assert _chat(client, session_id, {}, "Salut").status_code == 401
    assert provider.calls == []

    with patch("app.services.visitor_sessions.settings.visitor_session_max_messages", 1):
        assert _chat(client, session_id, headers, "Un").status_code == 200
        assert _chat(client, session_id, headers, "Deux").status_code == 429
    assert len(provider.calls) == 1


def test_invalid_messages_are_rejected(make_client):
    provider = ScriptedProvider()
    client = make_client(provider)
    session_id, headers, _ = _start(client)

    assert _chat(client, session_id, headers, "   ").status_code == 422
    assert _chat(client, session_id, headers, "x" * 2001).status_code == 422
    assert _chat(client, session_id, headers, "ok", language_hint="en").status_code == 422
    assert provider.calls == []
