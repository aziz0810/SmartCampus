"""Grounded answer generation over an explicitly supplied passage set."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path

from app.config import settings
from app.llm.context import ContextPart, assemble_context
from app.llm.schemas import ChatTurn
from app.llm.service import ChatService
from app.rag.context import PassageContext, build_context
from app.rag.types import GroundedAnswer, RetrievedPassage

RAG_PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "rag_answer_v1.md"
RAG_SYSTEM_PROMPT = RAG_PROMPT_FILE.read_text(encoding="utf-8").strip()
RAG_CLIENT_KEY = "rag-answer"
_CITATION = re.compile(r"\[(\d+)\]")
_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06ff]")
_ARABIZI_MARKERS = re.compile(
    r"\b(?:3lech|chnowa|chneya|kifech|nheb|najjem|famma|9addech|bch|winek)\b|\b[3579][a-z]",
    re.IGNORECASE,
)
_FRENCH_MARKERS = re.compile(
    r"\b(?:comment|pourquoi|quel(?:le)?s?|combien|frais|inscription|est-ce|je|vous|les|des|une|pour)\b",
    re.IGNORECASE,
)


def _no_information_text(question: str) -> str:
    """Choose a fixed local response in the likely language of the question."""
    if _ARABIC_SCRIPT.search(question):
        return "لا تتوفر لدي معلومات رسمية كافية للإجابة. يُرجى التواصل مع الإدارة المعنية."

    if _ARABIZI_MARKERS.search(question):
        return "Ma 3andich ma3loumet rasmiya kfeya bech njewbek. A3mel contact m3a l'idara."

    if _FRENCH_MARKERS.search(question) or re.search(r"[àâçéèêëîïôùûüÿœæ]", question, re.IGNORECASE):
        return "Je n’ai pas assez d’informations officielles pour répondre. Veuillez contacter l’administration concernée."

    return "I don’t have enough official information to answer. Please contact the relevant administration."


def _messages(
    question: str,
    context: PassageContext,
    history: Sequence[ChatTurn] | None,
    *,
    context_tokens: int = settings.llm_context_tokens,
    output_tokens: int = settings.llm_max_output_tokens,
    safety_tokens: int = settings.llm_context_safety_tokens,
) -> list[dict[str, str]]:
    passages_text = context.text or "(No passages were included.)"
    question_data = json.dumps(question, ensure_ascii=False)
    return assemble_context(
        [
            ContextPart("rag_prompt", ({"role": "system", "content": RAG_SYSTEM_PROMPT},)),
            ContextPart(
                "history",
                tuple({"role": turn.role, "content": turn.content} for turn in (history or ())),
                required=False,
            ),
            ContextPart(
                "retrieved_passages",
                ({"role": "user", "content": f"Numbered passages (JSON source data):\n{passages_text}"},),
            ),
            ContextPart("current_question", ({"role": "user", "content": f"Current question (JSON string):\n{question_data}"},)),
        ],
        context_tokens=context_tokens,
        output_tokens=output_tokens,
        safety_tokens=safety_tokens,
    ).messages


def _resolve_citations(
    answer: str, context: PassageContext
) -> tuple[str, tuple[RetrievedPassage, ...]]:
    available = {item.number: item.passage for item in context.passages}
    used: list[RetrievedPassage] = []
    seen_ids: set[int] = set()

    def keep_valid_citation(match: re.Match[str]) -> str:
        number = int(match.group(1))
        passage = available.get(number)
        if passage is None:
            return ""
        if passage.passage_id not in seen_ids:
            used.append(passage)
            seen_ids.add(passage.passage_id)
        return match.group(0)

    clean_answer = _CITATION.sub(keep_valid_citation, answer).strip()
    return clean_answer, tuple(used)


async def answer_with_passages(
    chat_service: ChatService,
    question: str,
    passages: Sequence[RetrievedPassage],
    *,
    history: Sequence[ChatTurn] | None = None,
    client_key: str = RAG_CLIENT_KEY,
) -> GroundedAnswer:
    """Answer from retrieved passages, returning only sources cited by the LLM."""
    context = build_context(passages, max_chars=settings.rag_context_max_chars)
    if not context.passages:
        return GroundedAnswer(
            text=_no_information_text(question),
            used_passages=(),
            model=chat_service.model,
            grounded=False,
        )

    reply = await chat_service.chat(
        messages=_messages(question, context, history),
        client_key=client_key,
    )
    answer, used_passages = _resolve_citations(reply.text, context)
    if not answer:
        answer = _no_information_text(question)
        used_passages = ()
    return GroundedAnswer(
        text=answer,
        used_passages=used_passages,
        model=reply.model,
        grounded=bool(used_passages),
    )
