from __future__ import annotations

import asyncio

import pytest

from app.llm.base import ChatReply, LLMUnavailableError, TokenUsage
from app.llm.schemas import ChatTurn
from app.rag import answer
from app.rag.types import RetrievedPassage


def _passage(passage_id: int, text: str) -> RetrievedPassage:
    return RetrievedPassage(
        passage_id=passage_id,
        document_id=passage_id + 100,
        version_id=passage_id + 200,
        title=f"Fees {passage_id}",
        category="frais",
        institution="IIT",
        page_number=4,
        section="Tuition",
        text=text,
        score=0.91,
    )


class FakeChatService:
    model = "qwen3:8b"

    def __init__(self, response: str = "Answer.", error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, object]] = []

    async def chat(self, *, messages, client_key):
        self.calls.append({"messages": messages, "client_key": client_key})
        if self.error is not None:
            raise self.error
        return ChatReply(
            text=self.response,
            model=self.model,
            provider="ollama",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5),
        )


def test_no_passages_returns_fixed_answer_without_calling_llm():
    service = FakeChatService()

    result = asyncio.run(answer.answer_with_passages(service, "Quels sont les frais ?", []))

    assert "informations officielles" in result.text
    assert result.used_passages == ()
    assert result.model == "qwen3:8b"
    assert result.grounded is False
    assert service.calls == []


def test_valid_citations_map_back_to_only_cited_passages_and_invalid_are_removed():
    first = _passage(1, "Frais annuels : 1200 TND.")
    second = _passage(2, "Le paiement peut être échelonné.")
    service = FakeChatService("Les frais sont de 1200 TND [1]. [999]")
    history = [ChatTurn(role="user", content="Je parle de la licence.")]

    result = asyncio.run(
        answer.answer_with_passages(
            service,
            "Combien coûtent les frais ?",
            [first, second],
            history=history,
        )
    )

    assert result.text == "Les frais sont de 1200 TND [1]."
    assert result.used_passages == (first,)
    assert result.grounded is True
    assert service.calls[0]["client_key"] == answer.RAG_CLIENT_KEY
    messages = service.calls[0]["messages"]
    assert messages[0] == {"role": "system", "content": answer.RAG_SYSTEM_PROMPT}
    assert messages[1] == {"role": "user", "content": "Je parle de la licence."}
    assert "Numbered passages (JSON source data)" in messages[2]["content"]
    assert "Combien coûtent les frais ?" in messages[3]["content"]


@pytest.mark.parametrize(
    "response", ["Les documents ne le précisent pas.", "Je ne sais pas [999]."]
)
def test_uncited_or_invalid_only_answer_is_not_grounded(response):
    service = FakeChatService(response)

    result = asyncio.run(
        answer.answer_with_passages(service, "Quelle est la date limite ?", [_passage(1, "Frais 1200 TND.")])
    )

    assert result.used_passages == ()
    assert result.grounded is False
    assert "[999]" not in result.text


def test_chat_service_errors_propagate():
    error = LLMUnavailableError(retryable=True)
    service = FakeChatService(error=error)

    with pytest.raises(LLMUnavailableError) as exc_info:
        asyncio.run(answer.answer_with_passages(service, "What are the fees?", [_passage(1, "Fees: 1200 TND.")]))

    assert exc_info.value is error


def test_caller_can_supply_client_key_for_chat_service_rate_limits():
    service = FakeChatService("Fees are 1200 TND [1].")

    asyncio.run(
        answer.answer_with_passages(
            service,
            "What are the fees?",
            [_passage(1, "Fees: 1200 TND.")],
            client_key="visitor-session-hash",
        )
    )

    assert service.calls[0]["client_key"] == "visitor-session-hash"


def test_no_passages_uses_arabic_fixed_response_without_llm():
    service = FakeChatService()

    result = asyncio.run(answer.answer_with_passages(service, "ما هي معلوم التسجيل؟", []))

    assert "معلومات رسمية" in result.text
    assert service.calls == []


def test_no_passages_uses_arabizi_fixed_response_without_llm():
    service = FakeChatService()

    result = asyncio.run(answer.answer_with_passages(service, "Chnowa les frais?", []))

    assert "Ma 3andich ma3loumet rasmiya" in result.text
    assert service.calls == []


def test_answer_with_only_invalid_citation_uses_safe_fallback():
    service = FakeChatService("[999]")

    result = asyncio.run(
        answer.answer_with_passages(service, "What are the fees?", [_passage(1, "Fees: 1200 TND.")])
    )

    assert result.text.startswith("I don’t have enough official information")
    assert result.used_passages == ()
    assert result.grounded is False
