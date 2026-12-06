"""Build bounded, citation-ready prompt context from retrieved passages."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from app.rag.types import RetrievedPassage


@dataclass(frozen=True, slots=True)
class NumberedPassage:
    number: int
    passage: RetrievedPassage


@dataclass(frozen=True, slots=True)
class PassageContext:
    text: str
    passages: tuple[NumberedPassage, ...]


def _normalized_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def _render_passage(number: int, passage: RetrievedPassage) -> str:
    # JSON quoting keeps document text and metadata inside data values. Newlines,
    # quotes, and control characters cannot break out into new prompt directives.
    payload = {
        "title": passage.title,
        "institution": passage.institution,
        "category": passage.category,
        "page": passage.page_number,
        "section": passage.section,
        "text": passage.text,
    }
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"[{number}] {serialized}"


def build_context(
    passages: Sequence[RetrievedPassage], *, max_chars: int
) -> PassageContext:
    """Render ranked passages without truncation, within ``max_chars``.

    The first occurrence wins when passages share an ID or normalized text.
    Oversized passages are skipped whole; later passages may still fit.
    """
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 0:
        raise ValueError("max_chars must be a non-negative integer.")

    blocks: list[str] = []
    included: list[NumberedPassage] = []
    seen_ids: set[int] = set()
    seen_text: set[str] = set()
    used_chars = 0

    for passage in passages:
        normalized = _normalized_text(passage.text)
        if not normalized or passage.passage_id in seen_ids or normalized in seen_text:
            continue

        number = len(included) + 1
        block = _render_passage(number, passage)
        candidate_length = used_chars + (2 if blocks else 0) + len(block)
        if candidate_length > max_chars:
            continue

        blocks.append(block)
        included.append(NumberedPassage(number=number, passage=passage))
        seen_ids.add(passage.passage_id)
        seen_text.add(normalized)
        used_chars = candidate_length

    return PassageContext(text="\n\n".join(blocks), passages=tuple(included))
