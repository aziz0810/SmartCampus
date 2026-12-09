from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timezone
from uuid import uuid4

from app.llm.base import ChatReply, TokenUsage
from app.models.catalog import Institution
from app.models.documents import Document, DocumentPassage, DocumentVersion
from app.rag.service import answer_question


class FixedEmbeddingProvider:
    def __init__(self, vector: list[float]) -> None:
        self.vector = vector

    async def embed(self, *, model, texts, batch_size, expected_dimension):
        assert model == "bge-m3"
        assert len(texts) == 1
        assert batch_size == 1
        assert expected_dimension == 1024
        return [self.vector]


class FixedChatService:
    model = "qwen3:8b"

    async def chat(self, *, messages, client_key):
        return ChatReply(
            text="The annual fee is 1200 TND [1].",
            model=self.model,
            provider="ollama",
            usage=TokenUsage(),
        )


def test_answer_question_searches_postgres_and_returns_citable_source(session):
    now = datetime.now(timezone.utc)
    institution = Institution(code=f"RAG{uuid4().hex[:8]}", name="IIT SA-55 test")
    session.add(institution)
    session.flush()

    document = Document(
        institution_id=institution.id,
        title="Tuition fees 2026-2027",
        category="frais",
        status="published",
        published_at=now,
        is_demo=True,
        source_note="SA-55 service test",
    )
    session.add(document)
    session.flush()

    content = "Annual tuition fees are 1200 TND."
    vector = [1.0, *([0.0] * 1023)]
    version = DocumentVersion(
        document_id=document.id,
        version_number=1,
        is_current=True,
        storage_key=f"sa55-test/{uuid4().hex}.pdf",
        original_filename="fees.pdf",
        mime_type="application/pdf",
        size_bytes=100,
        checksum_sha256=hashlib.sha256(content.encode()).hexdigest(),
        extraction_status="ok",
        extracted_at=now,
    )
    session.add(version)
    session.flush()
    passage = DocumentPassage(
        version_id=version.id,
        chunk_index=0,
        text=content,
        page_number=5,
        section="Tuition fees",
        content_sha256=hashlib.sha256(content.encode()).hexdigest(),
        embedding=vector,
        embedding_model="bge-m3",
    )
    session.add(passage)
    session.flush()
    retrieved = []

    answer = asyncio.run(
        answer_question(
            session,
            FixedEmbeddingProvider(vector),
            FixedChatService(),
            "What are the annual tuition fees?",
            institution_code=institution.code,
            category="frais",
            client_key=f"test:{uuid4()}",
            on_retrieved=retrieved.append,
        )
    )

    assert answer.grounded is True
    assert answer.used_passages[0].passage_id == passage.id
    assert answer.used_passages[0].title == "Tuition fees 2026-2027"
    assert answer.used_passages[0].page_number == 5
    assert retrieved == [1]
