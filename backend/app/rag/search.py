"""Cosine-similarity retrieval over current published document passages."""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.llm.base import LLMBadResponseError
from app.models.catalog import Institution
from app.models.documents import Document, DocumentPassage, DocumentVersion
from app.rag.embeddings import EmbeddingProvider
from app.rag.types import RetrievedPassage

MAX_QUERY_CHARACTERS = 4000
MIN_TOP_K = 1
MAX_TOP_K = 50
MIN_SCORE = -1.0
MAX_SCORE = 1.0


def _validate_query(query: str) -> str:
    if not isinstance(query, str):
        raise ValueError("query must be a string.")
    normalized = query.strip()
    if not normalized:
        raise ValueError("query must not be blank.")
    if len(normalized) > MAX_QUERY_CHARACTERS:
        raise ValueError(f"query must not exceed {MAX_QUERY_CHARACTERS} characters.")
    return normalized


def _validate_top_k(top_k: int | None) -> int:
    value = settings.rag_top_k if top_k is None else top_k
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_TOP_K <= value <= MAX_TOP_K:
        raise ValueError(f"top_k must be between {MIN_TOP_K} and {MAX_TOP_K}.")
    return value


def _validate_min_score(min_score: float | None) -> float:
    value = settings.rag_min_score if min_score is None else min_score
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not MIN_SCORE <= value <= MAX_SCORE
    ):
        raise ValueError(f"min_score must be between {MIN_SCORE} and {MAX_SCORE}.")
    return float(value)


def _eligible_passages(
    *,
    institution_code: str | None,
    formation_id: int | None,
    category: str | None,
):
    statement = (
        select(DocumentPassage.id)
        .join(DocumentVersion, DocumentVersion.id == DocumentPassage.version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .join(Institution, Institution.id == Document.institution_id)
        .where(
            Document.status == "published",
            DocumentVersion.is_current.is_(True),
            DocumentPassage.embedding_model == settings.embedding_model,
        )
    )
    if institution_code is not None:
        statement = statement.where(func.lower(Institution.code) == institution_code.strip().casefold())
    if formation_id is not None:
        statement = statement.where(Document.formation_id == formation_id)
    if category is not None:
        statement = statement.where(Document.category == category)
    return statement


def _validated_query_vector(vectors: object) -> list[float]:
    if (
        not isinstance(vectors, Sequence)
        or isinstance(vectors, (str, bytes))
        or len(vectors) != 1
    ):
        raise LLMBadResponseError()
    vector = vectors[0]
    if (
        not isinstance(vector, Sequence)
        or isinstance(vector, (str, bytes))
        or len(vector) != settings.embedding_dimension
    ):
        raise LLMBadResponseError()

    result: list[float] = []
    for value in vector:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise LLMBadResponseError()
        try:
            numeric = float(value)
        except (OverflowError, ValueError):
            raise LLMBadResponseError() from None
        if not math.isfinite(numeric):
            raise LLMBadResponseError()
        result.append(numeric)
    return result


async def search_passages(
    session: Session,
    provider: EmbeddingProvider,
    query: str,
    *,
    institution_code: str | None = None,
    formation_id: int | None = None,
    category: str | None = None,
    top_k: int | None = None,
    min_score: float | None = None,
) -> list[RetrievedPassage]:
    """Return the most similar eligible passages with citation metadata.

    ``score`` is cosine similarity (``1 - cosine_distance``), ordered highest
    first. The caller owns the synchronous SQLAlchemy session and the provider.
    """
    normalized_query = _validate_query(query)
    selected_top_k = _validate_top_k(top_k)
    selected_min_score = _validate_min_score(min_score)

    eligible = _eligible_passages(
        institution_code=institution_code,
        formation_id=formation_id,
        category=category,
    )
    if not session.scalar(select(exists(eligible))):
        return []

    vectors = await provider.embed(
        model=settings.embedding_model,
        texts=[normalized_query],
        batch_size=1,
        expected_dimension=settings.embedding_dimension,
    )
    query_vector = _validated_query_vector(vectors)

    cosine_distance = DocumentPassage.embedding.cosine_distance(query_vector)
    similarity = 1.0 - cosine_distance
    statement = (
        select(
            DocumentPassage.id,
            Document.id,
            DocumentVersion.id,
            Document.title,
            Document.category,
            Institution.name,
            DocumentPassage.page_number,
            DocumentPassage.section,
            DocumentPassage.text,
            similarity.label("score"),
        )
        .join(DocumentVersion, DocumentVersion.id == DocumentPassage.version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .join(Institution, Institution.id == Document.institution_id)
        .where(
            Document.status == "published",
            DocumentVersion.is_current.is_(True),
            DocumentPassage.embedding_model == settings.embedding_model,
            similarity >= selected_min_score,
        )
    )
    if institution_code is not None:
        statement = statement.where(func.lower(Institution.code) == institution_code.strip().casefold())
    if formation_id is not None:
        statement = statement.where(Document.formation_id == formation_id)
    if category is not None:
        statement = statement.where(Document.category == category)

    rows = session.execute(
        statement.order_by(cosine_distance.asc(), DocumentPassage.id.asc()).limit(max(selected_top_k * 4, 20))
    ).all()

    # Hybrid re-ranking: combine pgvector cosine similarity with exact ASCII keyword
    # overlap on title + section + text so specific track names rank #1.
    def _kw_tokens(val: str) -> set[str]:
        decomposed = unicodedata.normalize("NFKD", val.casefold())
        plain = "".join(c for c in decomposed if not unicodedata.combining(c))
        return {
            t for t in re.split(r"[^a-z0-9]+", plain)
            if len(t) >= 3 and t not in {
                "les", "des", "pour", "avec", "dans", "une", "est", "qui", "sur", "par",
                "the", "and", "for", "with", "what", "are", "from", "iit", "isb", "sfax",
            }
        }

    q_kw = _kw_tokens(normalized_query)
    scored_passages: list[tuple[float, RetrievedPassage]] = []
    for row in rows:
        dense_score = float(row[9])
        if q_kw:
            doc_kw = _kw_tokens(f"{row[3]} {row[7] or ''} {row[8][:400]}")
            kw_overlap = len(q_kw & doc_kw) / len(q_kw)
        else:
            kw_overlap = 0.0
        hybrid_score = 0.70 * dense_score + 0.30 * kw_overlap
        scored_passages.append(
            (
                hybrid_score,
                RetrievedPassage(
                    passage_id=row[0],
                    document_id=row[1],
                    version_id=row[2],
                    title=row[3],
                    category=row[4],
                    institution=row[5],
                    page_number=row[6],
                    section=row[7],
                    text=row[8],
                    score=dense_score,
                ),
            )
        )
    scored_passages.sort(key=lambda item: (-item[0], item[1].passage_id))
    return [passage for _, passage in scored_passages[:selected_top_k]]
