from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    """One page/section unit from SA-44.

    Split the input into another instance whenever the page or section changes;
    ``page_number`` may be absent for DOCX input.
    """

    text: str
    page_number: int | None = None
    section: str | None = None


@dataclass(frozen=True, slots=True)
class Chunk:
    document_version_id: int
    chunk_index: int
    text: str
    page_number: int | None
    section: str | None
    content_sha256: str


@dataclass(frozen=True, slots=True)
class EmbeddedChunk:
    chunk: Chunk
    embedding: tuple[float, ...]
    model: str


@dataclass(frozen=True, slots=True)
class RetrievedPassage:
    passage_id: int
    document_id: int
    version_id: int
    title: str
    category: str
    institution: str
    page_number: int | None
    section: str | None
    text: str
    score: float


@dataclass(frozen=True, slots=True)
class GroundedAnswer:
    text: str
    used_passages: tuple[RetrievedPassage, ...]
    model: str
    grounded: bool
