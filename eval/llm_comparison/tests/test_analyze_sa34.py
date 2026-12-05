import csv
import hashlib
import json

from eval.llm_comparison import analyze_sa34
from eval.llm_comparison.dataset.build_sa34 import OUTPUT_PATH
from eval.llm_comparison.dataset.loader import load_jsonl


# The analysis only keeps runs made on the active dataset (same hash).
DATASET_HASH = hashlib.sha256(OUTPUT_PATH.read_bytes()).hexdigest()


def _record(item, response, model="qwen3-8b", repeat=1, error=None, dataset_hash=DATASET_HASH):
    return {"prompt_id": item["id"], "model_id": model, "repeat": repeat, "is_warmup": False,
            "response": response, "scoring_response": response, "error": error,
            "dataset_hash": dataset_hash}


def _find(rows, style, mirror_of=None, category="mirror"):
    return next(r for r in rows if r["language_style"] == style and r["category"] == category
                and (mirror_of is None or r["mirror_of"] == mirror_of))


def test_analysis_scores_tags_and_review_sheet(tmp_path):
    rows = load_jsonl(OUTPUT_PATH)
    intent_ar = _find(rows, "ar_tn", "sa32-adm-01")
    intent_az = _find(rows, "arabizi", "sa32-adm-01")
    fees_ar = _find(rows, "ar_tn", "sa32-adm-15")
    fallback_mix = _find(rows, "fr_tn", category="fallback")
    raw = [
        _record(intent_ar, '{"intent": "program_info"}'),
        _record(intent_az, '{"intent": "orientation"}'),
        _record(fees_ar, json.dumps({"answer": "Les frais sont de 9000 TND.", "sources": []})),
        _record(fallback_mix, json.dumps({"answer": "Pouvez-vous reformuler en français ?", "sources": []})),
        _record(intent_az, "", error={"type": "timeout"}, repeat=2),
        {**_record(intent_ar, '{"intent": "smalltalk"}'), "is_warmup": True},
        # A run on an older version of the dataset must be ignored.
        _record(intent_ar, '{"intent": "smalltalk"}', repeat=3, dataset_hash="stale"),
    ]
    (tmp_path / "raw_runs.jsonl").write_text("\n".join(json.dumps(r) for r in raw), encoding="utf-8")
    baseline = tmp_path / "summary.csv"
    baseline.write_text(
        "model_id,task_type,language_style,intent_correct,grounded_fact_match,not_available_correct\n"
        "qwen3-8b,T1,fr,0.75,,\nqwen3-8b,T3,fr,,0.77,0.43\n",
        encoding="utf-8",
    )

    analyze_sa34.main(["--results-dir", str(tmp_path), "--baseline", str(baseline),
                       "--dataset", str(OUTPUT_PATH)])

    report = (tmp_path / "sa34_analysis.md").read_text(encoding="utf-8")
    assert "## qwen3-8b" in report
    assert "| T1 intent | 75% | 100% | 0% | n/a |" in report  # warm-up and stale run ignored
    assert "| T3 'non disponible' | 43% | 0% | n/a | n/a |" in report
    assert "FR/TN mix 100%" in report

    with (tmp_path / "sa34_error_review.csv").open(encoding="utf-8-sig") as handle:
        review = list(csv.DictReader(handle))
    tags = {r["prompt_id"] + "/" + r["repeat"]: r["auto_tags"] for r in review}
    assert tags[f"{intent_az['id']}/1"] == "wrong_intent:orientation"
    assert tags[f"{intent_az['id']}/2"] == "call_error:timeout"
    assert set(tags[f"{fees_ar['id']}/1"].split(";")) == {
        "not_in_arabic_script", "did_not_say_unavailable", "possible_invented_value"
    }
    assert all(r["manual_category"] == "" for r in review)


def test_no_runs_yet():
    result = analyze_sa34.analyse([], load_jsonl(OUTPUT_PATH))
    assert "No SA-34 runs found yet." in analyze_sa34.render_markdown(result, {})
