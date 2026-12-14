"""Strict offline validation for the versioned SA-57 question set."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LANGUAGES = {"fr", "en", "ar", "arabizi"}
CATEGORIES = {"admission", "programme", "frais", "calendrier", "reglement", "autre"}
QUESTION_FIELDS = {
    "id",
    "question",
    "language",
    "category",
    "institution",
    "answerable",
    "expected_document",
    "expected_page",
    "expected_section",
    "expected_keywords",
    "notes",
}
SOURCE_FIELDS = {
    "id",
    "title",
    "institution",
    "category",
    "language",
    "source_url",
    "sha256",
    "published_on",
    "page_count",
    "is_demo",
}


def load_sources(path: Path) -> dict[str, dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read corpus source manifest {path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ValueError("Corpus source manifest has an unsupported schema_version.")
    documents = payload.get("documents")
    if not isinstance(documents, list) or not documents:
        raise ValueError("Corpus source manifest must contain a non-empty documents list.")

    indexed: dict[str, dict[str, Any]] = {}
    for row_number, document in enumerate(documents, start=1):
        if not isinstance(document, dict) or not SOURCE_FIELDS <= document.keys():
            raise ValueError(f"Corpus source entry {row_number} is missing required fields.")
        if set(document) - (SOURCE_FIELDS | {"notes"}):
            raise ValueError(f"Corpus source entry {row_number} has unknown fields.")
        source_id = document["id"]
        if not isinstance(source_id, str) or not source_id.strip() or source_id in indexed:
            raise ValueError(f"Corpus source entry {row_number} has an invalid or duplicate id.")
        if document["institution"] not in {"iit", "isb"}:
            raise ValueError(f"Corpus source {source_id} has an unsupported institution.")
        if document["category"] not in CATEGORIES - {"autre"}:
            raise ValueError(f"Corpus source {source_id} has an unsupported category.")
        digest = document["sha256"]
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError(f"Corpus source {source_id} has an invalid SHA-256 digest.")
        if document["is_demo"] is not False:
            raise ValueError(f"Official corpus source {source_id} must have is_demo=false.")
        if not isinstance(document["page_count"], int) or isinstance(document["page_count"], bool) or document["page_count"] < 1:
            raise ValueError(f"Corpus source {source_id} has an invalid page_count.")
        indexed[source_id] = document
    return indexed


def load_questions(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"Cannot read SA-57 question dataset {path}: {exc}") from exc
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSONL at {path}:{line_number}: {exc.msg}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"Dataset row at {path}:{line_number} must be a JSON object.")
        rows.append(row)
    return rows


def validate_questions(
    rows: list[dict[str, Any]],
    sources: dict[str, dict[str, Any]],
    *,
    min_questions: int = 60,
) -> None:
    if len(rows) < min_questions:
        raise ValueError(f"SA-57 requires at least {min_questions} questions; found {len(rows)}.")

    ids: set[str] = set()
    language_counts = {language: 0 for language in LANGUAGES}
    answerable_count = 0
    for row_number, row in enumerate(rows, start=1):
        if set(row) != QUESTION_FIELDS:
            missing = sorted(QUESTION_FIELDS - row.keys())
            extra = sorted(row.keys() - QUESTION_FIELDS)
            raise ValueError(f"Dataset row {row_number} has wrong fields (missing={missing}, extra={extra}).")

        question_id = row["id"]
        if not isinstance(question_id, str) or not question_id.strip() or question_id in ids:
            raise ValueError(f"Dataset row {row_number} has an invalid or duplicate id.")
        ids.add(question_id)

        if not isinstance(row["question"], str) or not row["question"].strip():
            raise ValueError(f"Dataset row {question_id} has an empty question.")
        if row["language"] not in LANGUAGES:
            raise ValueError(f"Dataset row {question_id} has an unsupported language.")
        language_counts[row["language"]] += 1
        if row["category"] not in CATEGORIES:
            raise ValueError(f"Dataset row {question_id} has an unsupported category.")
        if row["institution"] not in {"iit", "isb"}:
            raise ValueError(f"Dataset row {question_id} has an unsupported institution.")
        if not isinstance(row["answerable"], bool):
            raise ValueError(f"Dataset row {question_id} must have a boolean answerable value.")
        if not isinstance(row["notes"], str):
            raise ValueError(f"Dataset row {question_id} must have a notes string.")
        if not isinstance(row["expected_keywords"], list) or any(
            not isinstance(keyword, str) or not keyword.strip() for keyword in row["expected_keywords"]
        ):
            raise ValueError(f"Dataset row {question_id} has invalid expected_keywords.")

        source_id = row["expected_document"]
        page = row["expected_page"]
        section = row["expected_section"]
        if row["answerable"]:
            answerable_count += 1
            if source_id not in sources:
                raise ValueError(f"Dataset row {question_id} references unknown source {source_id!r}.")
            if (not isinstance(page, int) or isinstance(page, bool) or page < 1) and not (
                isinstance(section, str) and section.strip()
            ):
                raise ValueError(f"Dataset row {question_id} needs an expected page or section.")
            if isinstance(page, int) and page > sources[source_id]["page_count"]:
                raise ValueError(f"Dataset row {question_id} points beyond the source page count.")
            if not row["expected_keywords"]:
                raise ValueError(f"Dataset row {question_id} needs expected fact keywords.")
            if sources[source_id]["institution"] != row["institution"]:
                raise ValueError(f"Dataset row {question_id} institution differs from its expected source.")
        elif source_id is not None or page is not None or section is not None or row["expected_keywords"]:
            raise ValueError(f"Unanswerable row {question_id} must not claim an expected source or fact.")

    low, high = 0.60, 0.80
    ratio = answerable_count / len(rows)
    if not low <= ratio <= high:
        raise ValueError(f"Answerable share must be between {low:.0%} and {high:.0%}; found {ratio:.1%}.")
    sparse = {language: count for language, count in language_counts.items() if count < 10}
    if sparse:
        raise ValueError(f"Each language needs at least 10 questions; sparse counts: {sparse}.")
