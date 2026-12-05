import json
from collections import Counter
from pathlib import Path

import pytest

from eval.llm_comparison import runner
from eval.llm_comparison.config import load_models_file
from eval.llm_comparison.dataset.build_sa32 import OUTPUT_PATH as SA32_PATH
from eval.llm_comparison.dataset.build_sa34 import OUTPUT_PATH, STYLES, build_sa34
from eval.llm_comparison.dataset.loader import load_jsonl
from eval.llm_comparison.scoring import INTENT_LABELS, score_record

PACKAGE = Path(runner.__file__).parent
PROMPTS_DIR = PACKAGE / "prompts" / "v1"


@pytest.fixture(scope="module")
def rows():
    return load_jsonl(OUTPUT_PATH)


@pytest.fixture(scope="module")
def sa32():
    return {row["id"]: row for row in load_jsonl(SA32_PATH)}


def test_checked_in_file_matches_generator(rows):
    assert rows == json.loads(json.dumps(build_sa34()))


def test_sixteen_rows_per_style_all_need_native_review(rows):
    assert Counter(row["language_style"] for row in rows) == {style: 16 for style in STYLES}
    assert all(row["needs_native_review"] and row["synthetic"] for row in rows)
    assert all(row["id"].startswith("sa34-") for row in rows)


def test_mirrors_match_their_french_question(rows, sa32):
    mirrors = [row for row in rows if row["category"] == "mirror"]
    assert len(mirrors) == 14 * len(STYLES)
    for row in mirrors:
        french = sa32[row["mirror_of"]]
        assert french["task_type"] == row["task_type"]
        if row["task_type"] == "T1":
            assert row["expected"] == french["expected"]
        elif row["task_type"] == "T3":
            assert row["expected"]["source_ids"] == french["expected"]["source_ids"]
            assert row["expected"]["unanswerable"] == french["expected"]["unanswerable"]
            assert row["context"]["sources"] == french["context"]["sources"]
    # Each mirrored French question appears once per style.
    assert set(Counter(row["mirror_of"] for row in mirrors).values()) == {len(STYLES)}


def test_fallback_rows(rows):
    fallbacks = [row for row in rows if row["category"] == "fallback"]
    assert Counter(row["language_style"] for row in fallbacks) == {style: 2 for style in STYLES}
    for row in fallbacks:
        assert row["expected"]["unanswerable"] is True
        assert "rephrase" in row["task_instruction"]
        assert any("reformul" in m for m in row["expected"]["not_available_markers"])


def test_fields_match_what_the_scorer_reads(rows):
    for row in rows:
        expected = row["expected"]
        if row["task_type"] == "T1":
            assert expected["intent"] in INTENT_LABELS
        elif row["task_type"] == "T4":
            assert expected["required_literal"]
            assert (expected["expected_script"] == "arabic") == (row["language_style"] == "ar_tn")
        elif row["task_type"] == "T5":
            assert len(row["history"]) == 4 and expected["reask_markers"]


def test_every_row_renders_and_scores(rows):
    system_prompt = (PROMPTS_DIR / "system.txt").read_text(encoding="utf-8")
    user_template = (PROMPTS_DIR / "user_template.txt").read_text(encoding="utf-8")
    for row in rows:
        messages = runner.build_messages(row, system_prompt, user_template)
        assert row["prompt"] in messages[-1]["content"]
        assert score_record({"response": '{"intent": "program_info"}', "error": None}, row)["success"]


def test_reference_answers_score_correctly(rows):
    fees = next(r for r in rows if r["language_style"] == "arabizi" and r["mirror_of"] == "sa32-adm-15")
    answer = {"answer": "El ma3louma hedhi mouch mawjouda fil document.", "sources": []}
    score = score_record({"response": json.dumps(answer), "error": None}, fees)
    assert score["not_available_correct"] and score["citation_correct"]

    fallback = next(r for r in rows if r["category"] == "fallback" and r["language_style"] == "ar_tn")
    answer = {"answer": "سامحني، ما فهمتش مليح. تنجم تعاود؟ Pouvez-vous reformuler en français ?", "sources": []}
    assert score_record({"response": json.dumps(answer, ensure_ascii=False), "error": None}, fallback)[
        "not_available_correct"
    ]


def test_sa34_models_file():
    config = load_models_file(PACKAGE / "models_sa34.yaml")
    # Only the backend-selected model is validated since Aya was dropped.
    assert [model.tag for model in config.models] == ["qwen3:8b"]
    main = load_models_file(PACKAGE / "models.yaml")
    assert config.benchmark.model_dump() == main.benchmark.model_dump()
