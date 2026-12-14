from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from eval.rag.sa57.validation import load_questions, load_sources, validate_questions

REPO_ROOT = Path(__file__).resolve().parents[4]
DATASET = REPO_ROOT / "eval" / "rag" / "sa57" / "dataset" / "sa57_questions.jsonl"
SOURCES = REPO_ROOT / "eval" / "rag" / "sa57" / "corpus_sources.json"


def test_sa57_dataset_schema_ids_languages_and_source_coverage():
    rows = load_questions(DATASET)
    sources = load_sources(SOURCES)

    validate_questions(rows, sources)

    assert len(rows) == 60
    assert Counter(row["language"] for row in rows) == {
        "fr": 15,
        "en": 15,
        "ar": 15,
        "arabizi": 15,
    }
    assert sum(row["answerable"] for row in rows) == 42
    assert all(source["is_demo"] is False for source in sources.values())


def test_answerable_question_requires_a_verified_source_and_location():
    sources = load_sources(SOURCES)
    row = load_questions(DATASET)[0]
    row["expected_document"] = "missing-official-document"

    with pytest.raises(ValueError, match="unknown source"):
        validate_questions([row], sources, min_questions=1)


def test_answerable_question_requires_page_or_section():
    sources = load_sources(SOURCES)
    row = load_questions(DATASET)[0]
    row["expected_page"] = None
    row["expected_section"] = None

    with pytest.raises(ValueError, match="expected page or section"):
        validate_questions([row], sources, min_questions=1)


def test_unanswerable_question_cannot_claim_a_source_or_gold_fact():
    sources = load_sources(SOURCES)
    row = load_questions(DATASET)[11]
    row["expected_document"] = "iit-student-guide-2024"

    with pytest.raises(ValueError, match="must not claim an expected source"):
        validate_questions([row], sources, min_questions=1)


def test_duplicate_ids_are_rejected():
    sources = load_sources(SOURCES)
    row = load_questions(DATASET)[0]

    with pytest.raises(ValueError, match="duplicate id"):
        validate_questions([row, dict(row)], sources, min_questions=1)


def test_dataset_jsonl_is_utf8_and_each_row_is_json():
    text = DATASET.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert all(isinstance(json.loads(line), dict) for line in text.splitlines() if line.strip())
