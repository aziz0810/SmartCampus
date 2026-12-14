"""Agent integration for read-only published-document lookup and citations."""

from __future__ import annotations

import json
import asyncio

from app.agent.orchestrator import _filter_cited_sources
from app.agent.registry import AgentActorContext
from app.llm.base import LLMUnavailableError
from app.agent.document_tools import (
    SearchOfficialDocumentsArgs,
    _handle_search_official_documents,
)
from app.rag.types import RetrievedPassage


class FakeEmbeddingProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, **_kwargs):
        self.calls += 1
        return [[0.0] * 1024]

    async def close(self):
        return None


def test_document_search_returns_and_persists_cited_source(
    make_agent_client, db_session, monkeypatch
) -> None:
    from app.agent import document_tools

    calls = []

    async def fake_search(session, provider, query, **kwargs):
        calls.append((query, kwargs))
        await provider.embed(model="bge-m3", texts=[query], batch_size=1, expected_dimension=1024)
        return [
            RetrievedPassage(
                passage_id=77,
                document_id=12,
                version_id=19,
                title="Guide des frais",
                category="frais",
                institution="Institut International de Technologie",
                page_number=4,
                section="Tarifs",
                text="Les frais annuels sont indiqués dans le guide officiel.",
                score=0.82,
            )
        ]

    monkeypatch.setattr(document_tools, "search_passages", fake_search)
    plan = json.dumps(
        {
            "detected_language": "fr",
            "intent": "tuition_fees",
            "tool_calls": [
                {
                    "tool": "search_official_documents",
                    "arguments": {"question": "Quels sont les frais annuels ?", "category": "frais"},
                }
            ],
        }
    )
    client, provider = make_agent_client(
        [plan, "Le guide officiel présente les frais annuels [1]."]
    )
    fake_embeddings = FakeEmbeddingProvider()
    client.app.state.embedding_provider = fake_embeddings
    created = client.post("/api/visitor-sessions")
    assert created.status_code == 201
    session = created.json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}

    response = client.post(
        f"/api/visitor-sessions/{session['session_id']}/agent-chat",
        headers=headers,
        json={"message": "Quels sont les frais annuels ?"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["sources"] == [
        {
            "type": "document_passage",
            "id": 77,
            "citation": 1,
            "title": "Guide des frais",
            "page": 4,
            "section": "Tarifs",
            "institution": "Institut International de Technologie",
            "excerpt": "Les frais annuels sont indiqués dans le guide officiel.",
        }
    ]
    assert body["tool_calls"][0]["status"] == "ok"
    assert calls[0][0] == "Quels sont les frais annuels ?"
    assert calls[0][1]["category"] == "frais"
    assert fake_embeddings.calls == 1
    assert "Les frais annuels sont indiqués" in provider.calls[1][1]["content"]

    messages = client.get(
        f"/api/visitor-sessions/{session['session_id']}/messages", headers=headers
    ).json()
    assert messages[-1]["sources"] == body["sources"]


def test_unknown_document_citation_is_removed_and_source_not_returned() -> None:
    answer, sources = _filter_cited_sources(
        "Réponse [1] et citation inconnue [8].",
        [{"type": "document_passage", "id": 4, "citation": 1}],
    )
    assert answer == "Réponse [1] et citation inconnue ."
    assert sources == [{"type": "document_passage", "id": 4, "citation": 1}]


def test_document_tool_uses_fake_embedding_and_explicitly_reports_empty(monkeypatch) -> None:
    from app.agent import document_tools

    class FakeSession:
        rollbacks = 0

        def rollback(self):
            self.rollbacks += 1

    class FakeProvider(FakeEmbeddingProvider):
        async def embed(self, **_kwargs):
            self.calls += 1
            return [[0.0] * 1024]

    session = FakeSession()
    provider = FakeProvider()
    monkeypatch.setattr(document_tools, "enabled_source_keys", lambda _db: {"published_documents"})

    async def empty_search(_session, embedding_provider, query, **kwargs):
        await embedding_provider.embed(texts=[query])
        assert kwargs["min_score"] == document_tools.settings.rag_min_score
        return []

    monkeypatch.setattr(document_tools, "search_passages", empty_search)
    result = asyncio.run(
        _handle_search_official_documents(
            session,
            AgentActorContext(actor_type="visitor", actor_key="test"),
            SearchOfficialDocumentsArgs(question="Calendrier officiel"),
            {"embedding_provider": provider},
        )
    )
    assert result["found"] is False
    assert result["available"] is True
    assert result["message"] == "No relevant published document passage was found."
    assert provider.calls == 1
    assert session.rollbacks == 1

    async def unavailable_search(*_args, **_kwargs):
        raise LLMUnavailableError()

    monkeypatch.setattr(document_tools, "search_passages", unavailable_search)
    unavailable = asyncio.run(
        _handle_search_official_documents(
            session,
            AgentActorContext(actor_type="visitor", actor_key="test"),
            SearchOfficialDocumentsArgs(question="Calendrier officiel"),
            {"embedding_provider": provider},
        )
    )
    assert unavailable["available"] is False
    assert unavailable["sources"] == []
    assert session.rollbacks == 2
