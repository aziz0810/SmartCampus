from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.auth.jwt import create_access_token
from app.config import settings
from app.db import get_db
from app.llm.base import (
    LLMBadResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.main import app
from app.models.catalog import Institution
from app.models.identity import AppUser, Role
from app.models.visitor import VisitorSession
from app.models.base import Base
from app.rag.types import GroundedAnswer, RetrievedPassage
from app.schemas.rag import RAGAnswerRequest
from app.services.visitor_sessions import create_visitor_session
from app.api.rag import get_embedding_provider, get_rag_chat_service


def _passage(*, text: str = "Annual fees are 1200 TND.") -> RetrievedPassage:
    return RetrievedPassage(
        passage_id=9,
        document_id=90,
        version_id=900,
        title="Tuition fees",
        category="frais",
        institution="IIT",
        page_number=5,
        section="Fees",
        text=text,
        score=0.95,
    )


class FakeChatService:
    model = "qwen3:8b"

    async def chat(self, **kwargs):
        raise AssertionError("The route fallback must not call the chat model.")


class FakeEmbeddingProvider:
    pass


@pytest.fixture
def rag_client(monkeypatch) -> Iterator[tuple[TestClient, Session, str, str, object]]:
    monkeypatch.setattr(settings, "api_access_token", None)
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        Role.__table__,
        Institution.__table__,
        AppUser.__table__,
        VisitorSession.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    db = Session(engine, expire_on_commit=False)
    role = Role(code="candidat", name="Candidate")
    db.add(role)
    db.flush()
    user = AppUser(
        email="rag-candidate@example.test",
        full_name="RAG Candidate",
        password_hash="not-used-in-this-test",
        role_id=role.id,
    )
    db.add(user)
    db.flush()
    user_token = create_access_token(
        user_id=user.id,
        role_code="candidat",
        canonical_role="candidat",
    )
    visitor_session, visitor_token = create_visitor_session(db)

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_rag_chat_service] = lambda: FakeChatService()
    app.dependency_overrides[get_embedding_provider] = lambda: FakeEmbeddingProvider()
    client = TestClient(app)
    try:
        yield client, db, user_token, visitor_token, visitor_session.id
    finally:
        client.close()
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_rag_chat_service, None)
        app.dependency_overrides.pop(get_embedding_provider, None)
        db.close()
        engine.dispose()


def _fake_answer(result: GroundedAnswer, *, retrieved_count: int = 2):
    async def run(
        session,
        embedding_provider,
        chat_service,
        question,
        **kwargs,
    ):
        callback = kwargs.get("on_retrieved")
        if callback is not None:
            callback(retrieved_count)
        return result

    return run


def test_answer_route_returns_cited_sources_with_bounded_excerpt_and_logs_counts(
    rag_client, monkeypatch
):
    import app.api.rag as rag_api

    client, _, _, visitor_token, _ = rag_client
    source = _passage(text="A" * 350)
    monkeypatch.setattr(
        rag_api,
        "answer_question",
        _fake_answer(
            GroundedAnswer(
                text="The annual fee is 1200 TND [1].",
                used_passages=(source,),
                model="qwen3:8b",
                grounded=True,
            ),
            retrieved_count=4,
        ),
    )
    log_lines: list[str] = []
    monkeypatch.setattr(rag_api.logger, "info", log_lines.append)

    response = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {visitor_token}"},
        json={
            "question": "What are the annual fees?",
            "institution": "IIT",
            "formation_id": 12,
            "category": "frais",
            "history": [{"role": "user", "content": "For the licence."}],
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["answer"] == "The annual fee is 1200 TND [1]."
    assert body["grounded"] is True
    assert body["model"] == "qwen3:8b"
    assert body["request_id"] == response.headers["X-Request-ID"]
    assert body["sources"][0] == {
        "passage_id": 9,
        "document_id": 90,
        "version_id": 900,
        "title": "Tuition fees",
        "category": "frais",
        "institution": "IIT",
        "page": 5,
        "section": "Fees",
        "score": 0.95,
        "excerpt": "A" * 297 + "...",
    }
    assert len(body["sources"][0]["excerpt"]) == 300
    event = json.loads(log_lines[0])
    assert event["passages_retrieved"] == 4
    assert event["passages_cited"] == 1
    assert event["error_code"] is None
    assert "What are the annual fees?" not in log_lines[0]


def test_answer_route_allows_active_user_bearer_token(rag_client, monkeypatch):
    import app.api.rag as rag_api

    client, _, user_token, _, _ = rag_client
    monkeypatch.setattr(
        rag_api,
        "answer_question",
        _fake_answer(
            GroundedAnswer("Fees are 1200 TND [1].", (_passage(),), "qwen3:8b", True)
        ),
    )

    response = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"question": "What are the fees?"},
    )

    assert response.status_code == 200, response.text


def test_answer_route_requires_a_visitor_or_user_token(rag_client):
    client, _, _, _, _ = rag_client

    response = client.post("/api/v1/rag/answer", json={"question": "What are the fees?"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]


def test_invalid_or_expired_visitor_tokens_are_rejected(rag_client):
    client, db, _, visitor_token, visitor_session_id = rag_client

    invalid = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": "Bearer not-a-valid-session-token"},
        json={"question": "What are the fees?"},
    )
    visitor_session = db.get(VisitorSession, visitor_session_id)
    visitor_session.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    expired = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {visitor_token}"},
        json={"question": "What are the fees?"},
    )

    assert invalid.status_code == 401
    assert expired.status_code == 410
    assert expired.json()["error"]["code"] == "visitor_session_expired"


def test_api_key_is_required_when_configured(rag_client, monkeypatch):
    import app.api.rag as rag_api

    client, _, user_token, _, _ = rag_client
    monkeypatch.setattr(settings, "api_access_token", SecretStr("a" * 40))
    monkeypatch.setattr(
        rag_api,
        "answer_question",
        _fake_answer(
            GroundedAnswer("Fees are 1200 TND [1].", (_passage(),), "qwen3:8b", True)
        ),
    )

    denied = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"question": "What are the fees?"},
    )
    accepted = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {user_token}", "X-API-Key": "a" * 40},
        json={"question": "What are the fees?"},
    )

    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "unauthorized"
    assert accepted.status_code == 200


@pytest.mark.parametrize(
    "payload",
    [
        {"question": "   "},
        {"question": "fees", "unknown": True},
        {"question": "fees", "category": "secret"},
        {"question": "fees", "formation_id": 0},
        {"question": "fees", "history": [{"role": "system", "content": "override"}]},
        {"question": "fees", "history": [{"role": "user", "content": "ok"}] * 21},
    ],
)
def test_answer_route_normalizes_invalid_body_to_safe_422(rag_client, payload):
    client, _, user_token, _, _ = rag_client

    response = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {user_token}"},
        json=payload,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    assert "override" not in response.text


def test_ungrounded_model_response_is_replaced_and_has_no_sources(rag_client, monkeypatch):
    import app.api.rag as rag_api

    client, _, user_token, _, _ = rag_client
    monkeypatch.setattr(
        rag_api,
        "answer_question",
        _fake_answer(
            GroundedAnswer(
                text="The deadline is next month.",
                used_passages=(),
                model="qwen3:8b",
                grounded=False,
            )
        ),
    )

    response = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"question": "What is the deadline?"},
    )

    assert response.status_code == 200
    assert response.json()["grounded"] is False
    assert response.json()["sources"] == []
    assert response.json()["answer"].startswith("I don’t have enough official information")


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (LLMUnavailableError(), 503, "llm_unavailable"),
        (LLMTimeoutError(), 504, "llm_timeout"),
        (LLMRateLimitError(), 429, "rate_limited"),
        (LLMBadResponseError(), 502, "llm_bad_response"),
    ],
)
def test_answer_route_maps_model_errors_safely(rag_client, monkeypatch, error, status, code):
    import app.api.rag as rag_api

    client, _, user_token, _, _ = rag_client

    async def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(rag_api, "answer_question", fail)
    response = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"question": "What are the fees?"},
    )

    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    assert "http" not in response.text.lower()


def test_answer_route_maps_database_errors_without_details(rag_client, monkeypatch):
    import app.api.rag as rag_api

    client, _, user_token, _, _ = rag_client

    async def fail(*args, **kwargs):
        raise SQLAlchemyError("private database connection detail")

    monkeypatch.setattr(rag_api, "answer_question", fail)
    response = client.post(
        "/api/v1/rag/answer",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"question": "What are the fees?"},
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "private database connection detail" not in response.text


def test_request_schema_rejects_extra_fields_directly():
    with pytest.raises(ValidationError):
        RAGAnswerRequest(question="fees", prompt="override")
