"""Application service for grounded question answering."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from sqlalchemy.orm import Session

from app.llm.schemas import ChatTurn
from app.llm.service import ChatService
from app.rag.answer import answer_with_passages
from app.rag.embeddings import EmbeddingProvider
from app.rag.search import search_passages
from app.rag.types import GroundedAnswer


async def answer_question(
    session: Session,
    embedding_provider: EmbeddingProvider,
    chat_service: ChatService,
    question: str,
    *,
    institution_code: str | None = None,
    formation_id: int | None = None,
    category: str | None = None,
    history: Sequence[ChatTurn] | None = None,
    client_key: str,
    on_retrieved: Callable[[int], None] | None = None,
) -> GroundedAnswer:
    """Search first, release the DB transaction, then generate the answer."""
    try:
        passages = await search_passages(
            session,
            embedding_provider,
            question,
            institution_code=institution_code,
            formation_id=formation_id,
            category=category,
        )
    finally:
        # Search is read-only. Roll back its read transaction before awaiting
        # the chat model so a DB connection is not held during generation.
        session.rollback()

    if on_retrieved is not None:
        on_retrieved(len(passages))

    answer = await answer_with_passages(
        chat_service,
        question,
        passages,
        history=history,
        client_key=client_key,
    )
    if answer.grounded:
        return answer

    # SA-55 must never expose uncited model text as an official answer.
    return await answer_with_passages(
        chat_service,
        question,
        [],
        history=history,
        client_key=client_key,
    )
