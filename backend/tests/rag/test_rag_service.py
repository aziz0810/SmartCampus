from __future__ import annotations

import asyncio

import pytest

from app.llm.base import ChatReply, LLMUnavailableError, TokenUsage
from app.rag import service
from app.rag.types import RetrievedPassage


def _passage() -> RetrievedPassage:
    return RetrievedPassage(
        passage_id=7,
        document_id=70,
        version_id=700,
        title="Tuition fees",
        category="frais",
        institution="IIT",
        page_number=4,
        section="Tariffs",
        text="Annual tuition fees are 1200 TND.",
        score=0.92,
    )


class FakeSession:
    def __init__(self) -> None:
        self.rollback_count = 0

    def rollback(self) -> None:
        self.rollback_count += 1


class FakeChatService:
    model = "qwen3:8b"

    def __init__(self, response: str = "Fees are 1200 TND [1].", error=None) -> None:
        self.response = response
        self.error = error
        self.calls = []

    async def chat(self, *, messages, client_key):
        self.calls.append((messages, client_key))
        if self.error is not None:
            raise self.error
        return ChatReply(
            text=self.response,
            model=self.model,
            provider="ollama",
            usage=TokenUsage(),
        )


async def _fake_search(session, provider, question, **filters):
    return [_passage()]


def test_search_session_is_rolled_back_before_model_call(monkeypatch):
    session = FakeSession()
    chat = FakeChatService()
    monkeypatch.setattr(service, "search_passages", _fake_search)
    retrieved_counts = []

    answer = asyncio.run(
        service.answer_question(
            session,
            object(),
            chat,
            "What are the fees?",
            institution_code="IIT",
            client_key="visitor:abc",
            on_retrieved=retrieved_counts.append,
        )
    )

    assert answer.grounded is True
    assert answer.used_passages == (_passage(),)
    assert session.rollback_count == 1
    assert retrieved_counts == [1]
    assert chat.calls[0][1] == "visitor:abc"


def test_no_passages_returns_fixed_answer_without_calling_chat(monkeypatch):
    async def empty_search(session, provider, question, **filters):
        return []

    monkeypatch.setattr(service, "search_passages", empty_search)
    session = FakeSession()
    chat = FakeChatService()
    retrieved_counts = []

    answer = asyncio.run(
        service.answer_question(
            session,
            object(),
            chat,
            "What are the fees?",
            client_key="user:3",
            on_retrieved=retrieved_counts.append,
        )
    )

    assert answer.grounded is False
    assert answer.used_passages == ()
    assert "official information" in answer.text
    assert session.rollback_count == 1
    assert retrieved_counts == [0]
    assert chat.calls == []


def test_uncited_model_text_is_replaced_with_fixed_no_information_answer(monkeypatch):
    monkeypatch.setattr(service, "search_passages", _fake_search)
    chat = FakeChatService("The deadline is next month.")

    answer = asyncio.run(
        service.answer_question(
            FakeSession(), object(), chat, "What is the deadline?", client_key="user:3"
        )
    )

    assert answer.grounded is False
    assert answer.used_passages == ()
    assert "I don’t have enough official information" in answer.text
    assert len(chat.calls) == 1


def test_search_errors_release_transaction_and_propagate(monkeypatch):
    error = LLMUnavailableError(retryable=True)

    async def failed_search(*args, **kwargs):
        raise error

    monkeypatch.setattr(service, "search_passages", failed_search)
    session = FakeSession()

    with pytest.raises(LLMUnavailableError) as exc_info:
        asyncio.run(
            service.answer_question(
                session, object(), FakeChatService(), "Question", client_key="user:3"
            )
        )

    assert exc_info.value is error
    assert session.rollback_count == 1
