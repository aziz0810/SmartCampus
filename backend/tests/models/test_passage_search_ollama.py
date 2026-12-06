from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.config import settings
from app.models.catalog import Institution
from app.models.documents import Document, DocumentPassage, DocumentVersion
from app.rag.embeddings import OllamaEmbeddingProvider
from app.rag.search import search_passages


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_OLLAMA_INTEGRATION") != "1",
    reason="Set RUN_OLLAMA_INTEGRATION=1 to run the required real Ollama retrieval check.",
)
def test_real_bge_m3_retrieves_fees_with_title_and_page(session):
    provider = OllamaEmbeddingProvider(
        settings.llm_base_url,
        connect_timeout_seconds=settings.llm_connect_timeout_seconds,
        request_timeout_seconds=settings.llm_timeout_seconds,
    )
    institution_code = f"SA53REAL{uuid4().hex[:8]}"
    passage_text = (
        "Les frais de scolarité annuels de la Licence sont fixés à 1 200 TND. "
        "Le paiement est effectué au début de chaque année universitaire."
    )

    async def run() -> None:
        try:
            vectors = await provider.embed(
                model=settings.embedding_model,
                texts=[passage_text],
                batch_size=1,
                expected_dimension=settings.embedding_dimension,
            )
            now = datetime.now(timezone.utc)
            institution = Institution(
                code=institution_code,
                name="Institut International de Technologie (SA-53 integration)",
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
                source_note="Real Ollama retrieval integration test",
            )
            session.add(document)
            session.flush()
            version = DocumentVersion(
                document_id=document.id,
                version_number=1,
                is_current=True,
                storage_key=f"sa53-integration/{uuid4().hex}.pdf",
                original_filename="frais-licence.pdf",
                mime_type="application/pdf",
                size_bytes=100,
                checksum_sha256=hashlib.sha256(passage_text.encode()).hexdigest(),
                extraction_status="ok",
                extracted_at=now,
            )
            session.add(version)
            session.flush()
            passage = DocumentPassage(
                version_id=version.id,
                chunk_index=0,
                text=passage_text,
                page_number=4,
                section="Frais de scolarité",
                content_sha256=hashlib.sha256(passage_text.encode()).hexdigest(),
                embedding=vectors[0],
                embedding_model=settings.embedding_model,
            )
            session.add(passage)
            session.flush()

            results = await search_passages(
                session,
                provider,
                "frais de scolarité",
                institution_code=institution_code,
                top_k=3,
                min_score=0.0,
            )
            assert results
            assert results[0].title == "Frais de scolarité Licence 2026-2027"
            assert results[0].page_number == 4
            assert results[0].section == "Frais de scolarité"
            assert results[0].text == passage_text
            assert results[0].score > 0
        finally:
            await provider.close()

    asyncio.run(run())
