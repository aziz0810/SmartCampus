from __future__ import annotations

import asyncio
import os

import pytest

from app.config import settings
from app.llm.factory import create_chat_service
from app.rag.answer import answer_with_passages
from app.rag.types import RetrievedPassage


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_QWEN_INTEGRATION") != "1",
    reason="Set RUN_QWEN_INTEGRATION=1 to run the real qwen3:8b RAG answer check.",
)
def test_real_qwen_answers_with_evidence_and_declines_missing_information():
    service = create_chat_service(settings)
    passage = RetrievedPassage(
        passage_id=1,
        document_id=1,
        version_id=1,
        title="Frais de scolarité de la Licence",
        category="frais",
        institution="IIT",
        page_number=4,
        section="Tarifs",
        text=(
            "Les frais annuels de scolarité de la Licence sont fixés à 1 200 TND. "
            "Le paiement est effectué au début de l'année universitaire."
        ),
        score=0.95,
    )

    async def run() -> None:
        try:
            supported = await answer_with_passages(
                service,
                "Quel est le montant des frais annuels de scolarité ?",
                [passage],
            )
            assert supported.grounded is True
            assert supported.used_passages == (passage,)
            assert "[1]" in supported.text
            assert "1 200" in supported.text or "1200" in supported.text

            unsupported = await answer_with_passages(
                service,
                "Quelle est la date limite de candidature ?",
                [passage],
            )
            text = unsupported.text.casefold()
            assert any(
                marker in text
                for marker in (
                    "ne précise pas",
                    "ne mentionne pas",
                    "pas d'information",
                    "pas assez d'information",
                    "ne peux pas confirmer",
                    "contacter l'administration",
                    "contactez l'administration",
                )
            ), unsupported.text
            assert not any(date in text for date in ("2024", "2025", "2026", "2027", "2028"))
        finally:
            await service.provider.close()

    asyncio.run(run())
