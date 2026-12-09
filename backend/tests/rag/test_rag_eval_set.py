"""SA-57: the RAG evaluation set stays consistent (sources exist, facts are in them)."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.rag.dataset import (  # noqa: E402
    MIN_UNANSWERABLE,
    TOPICS,
    Source,
    load_corpus,
    load_questions,
    normalize,
    validate,
)


def test_the_evaluation_set_is_consistent():
    corpus, questions = load_corpus(), load_questions()
    assert validate(corpus, questions) == []
    assert len(questions) >= 50
    assert sum(not q.answerable for q in questions) >= MIN_UNANSWERABLE
    assert {q.topic for q in questions} == set(TOPICS)


def test_questions_are_in_french_and_cover_the_ticket_topics():
    questions = load_questions()
    for topic in ("formations", "prerequis", "admission", "tarifs"):
        assert sum(q.topic == topic for q in questions) >= 4, topic
    assert all(q.question.rstrip().endswith("?") for q in questions)


def test_a_wrong_label_is_reported():
    corpus, questions = load_corpus(), load_questions()
    first = questions[0]
    broken = [
        replace(first, facts=("9 999 DT",)),
        replace(questions[1], sources=(Source("frais-2026", 99),)),
        replace(questions[-1], facts=("x",)),  # unanswerable with a fact
    ] + questions[2:-1]

    problems = validate(corpus, broken)

    assert any("'9 999 DT' is not in its source pages" in p for p in problems)
    assert any("frais-2026 p.99 does not exist" in p for p in problems)
    assert any("unanswerable" in p for p in problems)


def test_numbers_match_with_or_without_spaces():
    assert normalize("2 700 DT") == normalize("2700 dt") == "2700 dt"
    assert normalize("l’inscription") == "l'inscription"
