from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Iterator

from app.rag.types import Chunk, ExtractedPage

_PARAGRAPH_BREAK = re.compile(r"\n\s*\n+")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?؟۔…])[ \t]+")


def chunk_pages(
    document_version_id: int,
    pages: Iterable[ExtractedPage],
    *,
    chunk_size: int = 1200,
    chunk_overlap: int = 200,
) -> list[Chunk]:
    """Split extracted pages deterministically without crossing page/section bounds."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero.")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be non-negative and smaller than chunk_size.")

    chunks: list[Chunk] = []
    for page in pages:
        if not page.text or not page.text.strip():
            continue
        for text in _chunk_page(page.text, chunk_size, chunk_overlap):
            chunks.append(
                Chunk(
                    document_version_id=document_version_id,
                    chunk_index=len(chunks),
                    text=text,
                    page_number=page.page_number,
                    section=page.section,
                    content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                )
            )
    return chunks


def _chunk_page(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    normalized_newlines = text.replace("\r\n", "\n").replace("\r", "\n")
    current = ""
    result: list[str] = []

    for piece, separator in _page_pieces(normalized_newlines, chunk_size):
        if not current:
            current = piece
            continue

        candidate = f"{current}{separator}{piece}"
        if len(candidate) <= chunk_size:
            current = candidate
            continue

        result.append(current)
        available_for_overlap = max(0, chunk_size - len(separator) - len(piece))
        overlap = _overlap_suffix(current, min(chunk_overlap, available_for_overlap))
        current = f"{overlap}{separator}{piece}" if overlap else piece

    if current:
        result.append(current)
    return result


def _page_pieces(text: str, chunk_size: int) -> Iterator[tuple[str, str]]:
    """Yield normalized paragraphs, then sentences, then word-sized pieces."""
    first_piece_in_page = True
    for paragraph in _PARAGRAPH_BREAK.split(text):
        paragraph = "\n".join(" ".join(line.split()) for line in paragraph.split("\n")).strip()
        if not paragraph:
            continue

        if len(paragraph) <= chunk_size:
            yield paragraph, "" if first_piece_in_page else "\n\n"
            first_piece_in_page = False
            continue

        sentences = [part.strip() for part in _SENTENCE_BREAK.split(paragraph) if part.strip()]
        if not sentences:
            sentences = [paragraph]
        first_sentence_in_paragraph = True
        for sentence in sentences:
            separator = "" if first_piece_in_page else ("\n\n" if first_sentence_in_paragraph else " ")
            if len(sentence) <= chunk_size:
                yield sentence, separator
                first_piece_in_page = False
                first_sentence_in_paragraph = False
                continue

            first_piece_in_sentence = True
            for word_piece, word_separator in _split_sentence_by_words(sentence, chunk_size):
                yield word_piece, separator if first_piece_in_sentence else word_separator
                first_piece_in_page = False
                first_sentence_in_paragraph = False
                first_piece_in_sentence = False


def _split_sentence_by_words(sentence: str, chunk_size: int) -> Iterator[tuple[str, str]]:
    current = ""
    current_separator = ""
    pending_separator = ""
    for token in re.findall(r"\S+|\s+", sentence):
        if token.isspace():
            pending_separator = token
            continue

        word = token
        if len(word) > chunk_size:
            if current:
                yield current, current_separator
                current = ""
                current_separator = ""
            for offset in range(0, len(word), chunk_size):
                yield (
                    word[offset : offset + chunk_size],
                    pending_separator if offset == 0 else "",
                )
            pending_separator = ""
            continue

        candidate = f"{current}{pending_separator}{word}" if current else word
        if len(candidate) <= chunk_size:
            if not current:
                current_separator = pending_separator
            current = candidate
        else:
            yield current, current_separator
            current = word
            current_separator = pending_separator
        pending_separator = ""

    if current:
        yield current, current_separator


def _overlap_suffix(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""

    start = max(0, len(text) - max_chars)
    suffix = text[start:]
    if start > 0 and suffix and not text[start - 1].isspace():
        # Prefer starting on a word boundary. A single long token may still be
        # overlapped in the middle because word splitting is the last resort.
        boundary = re.search(r"\s+", suffix)
        if boundary is not None:
            suffix = suffix[boundary.end() :]
    return suffix.strip()
