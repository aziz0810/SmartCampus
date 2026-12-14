from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from eval.rag.sa57.run_retrieval import build_report, score_question
from eval.rag.sa57.validation import load_questions, load_sources

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_hit_requires_expected_document_and_page_and_keywords():
    question = load_questions(REPO_ROOT / "eval/rag/sa57/dataset/sa57_questions.jsonl")[0]
    sources = load_sources(REPO_ROOT / "eval/rag/sa57/corpus_sources.json")
    title = sources[question["expected_document"]]["title"]
    wrong_page = SimpleNamespace(title=title, page_number=2, section=None, text="diplôme de préparatoire Génie civil", score=0.9)
    right_page = SimpleNamespace(title=title, page_number=question["expected_page"], section=None, text="diplôme de préparatoire Génie civil", score=0.8)

    metrics = score_question(question, [wrong_page, right_page], sources)

    assert metrics["document_rank"] == 1
    assert metrics["hit_rank"] == 2
    assert metrics["keyword_hit"] is True
    assert metrics["top1_score"] == 0.9


def test_unanswerable_score_is_recorded_for_false_positive_distribution():
    question = load_questions(REPO_ROOT / "eval/rag/sa57/dataset/sa57_questions.jsonl")[11]
    sources = load_sources(REPO_ROOT / "eval/rag/sa57/corpus_sources.json")
    passage = SimpleNamespace(title="some IIT document", page_number=1, section=None, text="text", score=0.67)

    metrics = score_question(question, [passage], sources)
    report = build_report({question["id"]: metrics}, [question], 5)

    assert metrics["top1_score"] == 0.67
    assert "0.6700" in report
