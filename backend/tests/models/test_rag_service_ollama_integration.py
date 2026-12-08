from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.config import settings
from app.llm.factory import create_chat_service
from app.models.catalog import Institution
from app.models.documents import Document, DocumentPassage, DocumentVersion
from app.rag.factory import create_embedding_provider
from app.rag.service import answer_question


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_RAG_OLLAMA_INTEGRATION") != "1",
    reason="Set RUN_RAG_OLLAMA_INTEGRATION=1 to run real bge-m3 and qwen3:8b end to end.",
)
def test_real_embedding_and_qwen_return_a_cited_fees_answer(session):
    embedding_provider = create_embedding_provider(settings)
    chat_service = create_chat_service(settings)
    institution_code = f"RAGQ{uuid4().hex[:8]}"
    content = (
        "Les frais annuels de scolarité de la Licence sont fixés à 1 200 TND. "
        "Le paiement est effectué au début de l'année universitaire."
    )

    async def run() -> None:
        try:
            vectors = await embedding_provider.embed(
                model=settings.embedding_model,
                texts=[content],
                batch_size=1,
                expected_dimension=settings.embedding_dimension,
            )
            now = datetime.now(timezone.utc)
            institution = Institution(
                code=institution_code,
                name="Institut International de Technologie (SA-55)",
            )
            session.add(institution)
            session.flush()
            document = Document(
                institution_id=institution.id,
                title="Frais de scolarité Licence 2026-2027",
                category="frais",
                status="published",
                published_at=now,
                is_demo=True,
                source_note="SA-55 real Ollama integration test",
            )
            session.add(document)
            session.flush()
            version = DocumentVersion(
                document_id=document.id,
                version_number=1,
                is_current=True,
                storage_key=f"sa55-integration/{uuid4().hex}.pdf",
                original_filename="frais-licence.pdf",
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
                page_number=4,
                section="Frais de scolarité",
                content_sha256=hashlib.sha256(content.encode()).hexdigest(),
                embedding=vectors[0],
                embedding_model=settings.embedding_model,
            )
            session.add(passage)
            session.flush()

            result = await answer_question(
                session,
                embedding_provider,
                chat_service,
                "Quel est le montant des frais annuels de scolarité ?",
                institution_code=institution_code,
                category="frais",
                client_key=f"integration:{uuid4()}",
            )

            assert result.grounded is True
            assert result.used_passages[0].passage_id == passage.id
            assert result.used_passages[0].title == "Frais de scolarité Licence 2026-2027"
            assert result.used_passages[0].page_number == 4
            assert "[1]" in result.text
            assert "1 200" in result.text or "1200" in result.text
        finally:
            await embedding_provider.close()
            await chat_service.provider.close()

    asyncio.run(run())
