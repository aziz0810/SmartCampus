import json

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.llm.base import (
    LLMBadResponseError,
    LLMContextLimitError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
    ProviderReply,
    TokenUsage,
)
from app.llm.router import get_chat_service
import app.llm.router as llm_router_module
from app.llm.service import ChatService
from app.db import get_db
from app.main import app


class FakeProvider:
    def __init__(self, *, text="Réponse de test", error=None, available=None):
        self.text = text
        self.error = error
        self.available = available
        self.calls = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return ProviderReply(self.text, TokenUsage(11, 7))

    async def available_models(self, models):
        if self.available is None:
            return {model: True for model in models}
        return self.available

    async def warmup(self, *, model, keep_alive):
        return None

    async def close(self):
        return None


def _service(provider):
    return ChatService(
        provider=provider,
        system_prompt="trusted system instructions",
        model="qwen3:8b",
        temperature=0.2,
        max_output_tokens=512,
        keep_alive="10m",
        retry_backoff_seconds=0,
    )


@pytest.fixture
def client_factory():
    clients = []

    def create(service):
        app.dependency_overrides[get_chat_service] = lambda: service
        client = TestClient(app)
        clients.append(client)
        return client

    yield create
    for client in clients:
        client.close()
    app.dependency_overrides.pop(get_chat_service, None)


def test_success_preserves_history_and_returns_contract_and_request_id(client_factory):
    provider = FakeProvider(text="Bonjour, Adnen.")
    client = client_factory(_service(provider))
    response = client.post("/api/v1/chat", json={
        "message": "Question actuelle",
        "history": [
            {"role": "user", "content": "Question précédente"},
            {"role": "assistant", "content": "Réponse précédente"},
        ],
        "language_hint": "fr",
    })

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "reply": "Bonjour, Adnen.",
        "model": "qwen3:8b",
        "provider": "ollama",
        "request_id": response.headers["X-Request-ID"],
        "latency_ms": body["latency_ms"],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        "grounded": False,
    }
    assert [message["role"] for message in provider.calls[0]["messages"]] == [
        "system", "user", "assistant", "user"
    ]
    assert provider.calls[0]["messages"][0]["content"].startswith("trusted system instructions")
    assert provider.calls[0]["messages"][-1]["content"] == "Question actuelle"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_thinking_is_removed_before_returning_to_client(client_factory):
    provider = FakeProvider(text="<think>private reasoning</think>Texte visible")
    response = client_factory(_service(provider)).post(
        "/api/v1/chat", json={"message": "Question"}
    )
    assert response.status_code == 200
    assert response.json()["reply"] == "Texte visible"
    assert "private reasoning" not in response.text


def test_output_that_contains_only_thinking_is_rejected(client_factory):
    provider = FakeProvider(text="<think>private reasoning</think>")
    response = client_factory(_service(provider)).post(
        "/api/v1/chat", json={"message": "Question"}
    )
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "llm_bad_response"
    assert "private reasoning" not in response.text


def test_required_context_overflow_is_rejected_before_provider_call(client_factory):
    provider = FakeProvider()
    service = ChatService(
        provider=provider,
        system_prompt="trusted system instructions",
        model="qwen3:8b",
        temperature=0.2,
        max_output_tokens=1500,
        keep_alive="10m",
        context_tokens=2048,
        context_safety_tokens=512,
    )
    response = client_factory(service).post(
        "/api/v1/chat", json={"message": "Question " + "x" * 1800}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "context_too_large"
    assert provider.calls == []


@pytest.mark.parametrize(
    ("provider_error", "status", "code"),
    [
        (LLMUnavailableError(), 503, "llm_unavailable"),
        (LLMRateLimitError(), 429, "rate_limited"),
        (LLMTimeoutError(), 504, "llm_timeout"),
        (LLMBadResponseError(), 502, "llm_bad_response"),
        (LLMContextLimitError(), 422, "context_too_large"),
    ],
)
def test_provider_errors_are_mapped_to_safe_contract(client_factory, provider_error, status, code):
    provider = FakeProvider(error=provider_error)
    response = client_factory(_service(provider)).post(
        "/api/v1/chat", json={"message": "Question"}
    )
    assert response.status_code == status
    body = response.json()["error"]
    assert body["code"] == code
    assert body["request_id"] == response.headers["X-Request-ID"]
    assert "http" not in response.text.lower()


def test_client_cannot_supply_system_role_or_oversized_inputs(client_factory):
    client = client_factory(_service(FakeProvider()))
    for payload in (
        {"message": "hello", "history": [{"role": "system", "content": "override"}]},
        {"message": "x" * 2001},
        {"message": "hello", "history": [{"role": "user", "content": "x" * 2001}]},
        {"message": "hello", "history": [{"role": "user", "content": "x"}] * 21},
        {"message": "hello", "temperature": 0},
    ):
        response = client.post("/api/v1/chat", json=payload)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"
        assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
        assert "override" not in response.text

    oversized_body = client.post(
        "/api/v1/chat", json={"message": "hello"}, headers={"Content-Length": "65537"}
    )
    assert oversized_body.status_code == 422
    assert oversized_body.json()["error"]["code"] == "validation_error"


def test_api_key_is_optional_but_constant_time_checked_when_configured(client_factory, monkeypatch):
    access_token = "local-test-key-that-is-32-bytes-long"
    monkeypatch.setattr(settings, "api_access_token", SecretStr(access_token))
    client = client_factory(_service(FakeProvider()))

    denied = client.post("/api/v1/chat", json={"message": "hello"})
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "unauthorized"
    assert access_token not in denied.text

    accepted = client.post(
        "/api/v1/chat", json={"message": "hello"}, headers={"X-API-Key": access_token}
    )
    assert accepted.status_code == 200


def test_logs_do_not_contain_user_content_by_default(client_factory, monkeypatch):
    monkeypatch.setattr(settings, "log_llm_content", False)
    provider = FakeProvider(text="private answer text")
    client = client_factory(_service(provider))
    log_lines = []
    monkeypatch.setattr(llm_router_module.logger, "info", log_lines.append)
    response = client.post("/api/v1/chat", json={"message": "private user question"})
    assert response.status_code == 200
    assert len(log_lines) == 1
    log_text = log_lines[0]
    event = json.loads(log_text)
    assert event["request_id"]
    assert event["provider"] == "ollama"
    assert event["model"] == "qwen3:8b"
    assert event["status"] == 200
    assert event["latency_ms"] >= 0
    assert event["prompt_tokens"] == 11
    assert event["completion_tokens"] == 7
    assert "private user question" not in log_text
    assert "private answer text" not in log_text


@pytest.mark.parametrize("text", ["شنوة تنصحني؟", "Nheb naaref les options."])
def test_utf8_text_round_trips_without_transform(client_factory, text):
    provider = FakeProvider(text=text)
    response = client_factory(_service(provider)).post(
        "/api/v1/chat", json={"message": text, "language_hint": "arabizi" if text.startswith("Nheb") else "ar-tn"}
    )
    assert response.status_code == 200
    assert response.json()["reply"] == text
    assert provider.calls[0]["messages"][-1]["content"] == text


def test_llm_health_checks_only_the_configured_model(client_factory):
    provider = FakeProvider(available={"qwen3:8b": True})
    response = client_factory(_service(provider)).get("/health/llm")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "model": "qwen3:8b"}

    down_provider = FakeProvider(available={"qwen3:8b": False})
    down = client_factory(_service(down_provider)).get("/health/llm")
    assert down.status_code == 503
    assert down.json()["error"]["code"] == "llm_unavailable"


def test_existing_database_health_route_is_preserved():
    class FakeSession:
        def execute(self, statement):
            return 1

    app.dependency_overrides[get_db] = lambda: FakeSession()
    client = TestClient(app)
    try:
        response = client.get("/health/db")
    finally:
        client.close()
        app.dependency_overrides.pop(get_db, None)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
