"""Read-only official document search tool for the agent."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.agent.config_service import enabled_source_keys
from app.agent.registry import AgentActorContext, AgentToolSpec, ToolRegistry
from app.config import settings
from app.llm.base import (
    LLMBadResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.rag.context import build_context
from app.rag.search import search_passages


class SearchOfficialDocumentsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=1,
        max_length=2000,
        description="Question portant sur les documents officiels.",
    )
    institution: str | None = Field(
        default=None,
        max_length=20,
        description="Code d'établissement, par exemple IIT ou ISB.",
    )
    formation_id: int | None = Field(
        default=None,
        ge=1,
        description="ID de formation optionnel pour filtrer les documents.",
    )
    category: Literal["admission", "programme", "reglement", "frais", "calendrier", "autre"] | None = Field(
        default=None,
        description="Catégorie optionnelle du document officiel.",
    )

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Question cannot be blank.")
        return value.strip()

    @field_validator("institution")
    @classmethod
    def normalize_institution(cls, value: str | None) -> str | None:
        return value.strip().casefold() or None if value is not None else None


def _excerpt(text: str, limit: int = 360) -> str:
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 1].rstrip() + "…"


async def _handle_search_official_documents(
    db: Session,
    _actor: AgentActorContext,
    args: SearchOfficialDocumentsArgs,
    runtime_context: Mapping[str, Any],
) -> dict[str, Any]:
    provider = runtime_context.get("embedding_provider")
    try:
        if "published_documents" not in enabled_source_keys(db):
            return {
                "found": False,
                "available": False,
                "passages": [],
                "sources": [],
                "message": "Official document search is disabled by the administrator.",
            }
        if provider is None:
            return {
                "found": False,
                "available": False,
                "passages": [],
                "sources": [],
                "message": "Official document search is currently unavailable.",
            }
        if not hasattr(provider, "embed"):
            raise TypeError("Invalid embedding provider.")

        passages = await search_passages(
            db,
            provider,
            args.question,
            institution_code=args.institution,
            formation_id=args.formation_id,
            category=args.category,
            top_k=settings.rag_top_k,
            min_score=settings.rag_min_score,
        )
        context = build_context(passages, max_chars=settings.rag_context_max_chars)
    except (LLMBadResponseError, LLMRateLimitError, LLMTimeoutError, LLMUnavailableError):
        return {
            "found": False,
            "available": False,
            "passages": [],
            "sources": [],
            "message": "Official document search is temporarily unavailable.",
        }
    finally:
        db.rollback()

    source_rows: list[dict[str, Any]] = []
    passage_rows: list[dict[str, Any]] = []
    for numbered in context.passages:
        passage = numbered.passage
        source_rows.append(
            {
                "type": "document_passage",
                "id": passage.passage_id,
                "citation": numbered.number,
                "title": passage.title,
                "page": passage.page_number,
                "section": passage.section,
                "institution": passage.institution,
                "excerpt": _excerpt(passage.text),
            }
        )
        passage_rows.append(
            {
                "citation": numbered.number,
                "title": passage.title,
                "page": passage.page_number,
                "section": passage.section,
                "institution": passage.institution,
                "score": round(passage.score, 4),
                "text": passage.text,
            }
        )

    found = bool(passage_rows)
    return {
        "found": found,
        "available": True,
        "count": len(passage_rows),
        "passages": passage_rows,
        "sources": source_rows,
        "message": None if found else "No relevant published document passage was found.",
    }


def register_document_tools(registry: ToolRegistry) -> None:
    registry.register(
        AgentToolSpec(
            name="search_official_documents",
            description=(
                "Search published official documents for rules, fees, admission criteria, "
                "deadlines, calendars and procedures. Returns bounded passage text and "
                "citation numbers [n] with title, page, section and institution."
            ),
            args_schema=SearchOfficialDocumentsArgs,
            handler=_handle_search_official_documents,
            allowed_actors=frozenset({"visitor", "candidat", "responsable"}),
            mutating=False,
            grounding_source=True,
            context_aware=True,
        )
    )
