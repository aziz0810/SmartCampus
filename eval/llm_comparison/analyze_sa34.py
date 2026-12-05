"""SA-34 analysis: dialect understanding vs French, error tags and clarification rate.

After a benchmark run on the SA-34 dataset (see models_sa34.yaml), run from the
repository root:

    python -m eval.llm_comparison.analyze_sa34

It writes, next to the run's raw_runs.jsonl:
- sa34_analysis.md: success per model x style x task, the SA-33 French
  baseline for the same task, clarification rate and automatic error tags;
- sa34_error_review.csv: every failed answer with its automatic tags and two
  empty columns (manual_category, comment) for the native-speaker review.

Automatic tags are heuristics. The final error analysis is the manual review.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from eval.llm_comparison.config import PACKAGE_ROOT
from eval.llm_comparison.dataset.loader import load_jsonl
from eval.llm_comparison.scoring import parse_json_object, score_record

DEFAULT_DATASET = PACKAGE_ROOT / "dataset" / "sa34_dialect_balanced.jsonl"
DEFAULT_RESULTS_DIR = PACKAGE_ROOT / "results" / "sa34"
DEFAULT_BASELINE = PACKAGE_ROOT / "results" / "summary.csv"
STYLES = ("ar_tn", "arabizi", "fr_tn")
STYLE_LABELS = {"fr": "French (SA-33)", "ar_tn": "Derja (Arabic script)", "arabizi": "Arabizi", "fr_tn": "FR/TN mix"}
TASK_LABELS = {
    "T1": "T1 intent",
    "T2": "T2 profile (F1)",
    "T3": "T3 answer with source",
    "T3U": "T3 'non disponible'",
    "T4": "T4 language and name kept",
    "T5": "T5 memory, no re-ask",
}
ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿ]")
DIGITS = re.compile(r"\d")


def task_key(item: dict[str, Any]) -> str:
    if item["task_type"] == "T3" and item["expected"].get("unanswerable"):
        return "FALLBACK" if item.get("category") == "fallback" else "T3U"
    return item["task_type"]


def success(item: dict[str, Any], score: dict[str, Any]) -> float | None:
    """One number in [0, 1] per answer, with the same meaning as the SA-33 metric."""
    if not score["success"]:
        return 0.0
    key = task_key(item)
    if key == "T1":
        return float(bool(score["intent_correct"]))
    if key == "T2":
        return float(score["profile_f1"] or 0.0)
    if key == "T3":
        return float(bool(score["citation_correct"]) and bool(score["grounded_fact_match"]))
    if key in {"T3U", "FALLBACK"}:
        return float(bool(score["not_available_correct"]))
    if key == "T4":
        ok = bool(score["program_name_preserved"])
        if item["expected"].get("expected_script") == "arabic":
            ok = ok and bool(score["arabic_script_detected_heuristic"])
        return float(ok)
    if key == "T5":
        return float(bool(score["known_facts_present_heuristic"]) and bool(score["no_reask_heuristic"]))
    return None


def error_tags(item: dict[str, Any], record: dict[str, Any], score: dict[str, Any]) -> list[str]:
    if record.get("error"):
        return [f"call_error:{record['error'].get('type', 'unknown')}"]
    tags: list[str] = []
    response = record.get("scoring_response") or record.get("response") or ""
    parsed = parse_json_object(response)
    key = task_key(item)
    if item["task_type"] in {"T1", "T2", "T3"} and score["json_valid"] is False:
        tags.append("invalid_json")
    if key == "T1" and parsed:
        tags.append(f"wrong_intent:{parsed.get('intent')}")
    if key == "T2":
        tags.append("profile_mismatch")
    answer = (parsed or {}).get("answer", response) if item["task_type"] == "T3" else response
    if item["language_style"] == "ar_tn" and key in {"T3", "T3U", "T4", "T5", "FALLBACK"} and not ARABIC.search(str(answer)):
        tags.append("not_in_arabic_script")
    if key == "T3":
        if not score["citation_correct"]:
            tags.append("wrong_citation")
        if not score["grounded_fact_match"]:
            tags.append("missed_fact")
    if key == "T3U":
        tags.append("did_not_say_unavailable")
        if DIGITS.search(str(answer)):
            tags.append("possible_invented_value")
    if key == "FALLBACK":
        tags.append("no_rephrase_request")
    if key == "T4" and not score["program_name_preserved"]:
        tags.append("name_changed")
    if key == "T5":
        if not score["known_facts_present_heuristic"]:
            tags.append("forgot_facts")
        if not score["no_reask_heuristic"]:
            tags.append("re_asked")
    return tags or ["other"]


def french_baseline(summary_path: Path) -> dict[str, dict[str, float]]:
    """SA-33 French metrics per model, mapped to the SA-34 task keys."""
    if not summary_path.exists():
        return {}
    with summary_path.open(encoding="utf-8") as handle:
        rows = [r for r in csv.DictReader(handle) if r.get("language_style") == "fr"]

    def num(row: dict[str, str], column: str) -> float | None:
        value = row.get(column)
        return float(value) if value not in (None, "") else None

    result: dict[str, dict[str, float]] = defaultdict(dict)
    for row in rows:
        model, task = row["model_id"], row["task_type"]
        candidates = {
            "T1": [("T1", num(row, "intent_correct"))],
            "T2": [("T2", num(row, "profile_f1"))],
            "T3": [("T3", num(row, "grounded_fact_match")), ("T3U", num(row, "not_available_correct"))],
            "T4": [("T4", num(row, "program_name_preserved"))],
            "T5": [("T5", num(row, "no_reask_heuristic"))],
        }.get(task, [])
        for key, value in candidates:
            if value is not None:
                result[model][key] = value
    return dict(result)


def analyse(raw_rows: list[dict[str, Any]], dataset: list[dict[str, Any]]) -> dict[str, Any]:
    items = {item["id"]: item for item in dataset}
    per_cell: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    tag_counts: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    failures: list[dict[str, Any]] = []
    for record in raw_rows:
        item = items.get(record.get("prompt_id"))
        if item is None or record.get("is_warmup"):
            continue
        score = score_record(record, item)
        value = success(item, score)
        if value is None:
            continue
        model, style, key = record["model_id"], item["language_style"], task_key(item)
        per_cell[(model, style, key)].append(value)
        if value < 1.0:
            tags = error_tags(item, record, score)
            tag_counts[(model, style)].update(tags)
            failures.append({
                "prompt_id": item["id"], "model_id": model, "language_style": style,
                "task": key, "mirror_of": item.get("mirror_of") or "", "repeat": record.get("repeat"),
                "prompt": item["prompt"],
                "response": (record.get("scoring_response") or record.get("response") or "")[:600],
                "auto_tags": ";".join(tags), "manual_category": "", "comment": "",
            })
    means = {cell: sum(values) / len(values) for cell, values in per_cell.items()}
    return {"means": means, "counts": {c: len(v) for c, v in per_cell.items()},
            "tags": tag_counts, "failures": failures}


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def _latest_compatible_rows(raw_rows: list[dict[str, Any]], dataset_path: Path, results_dir: Path) -> list[dict[str, Any]]:
    """Keep only rows for the active dataset and its latest recorded prompt/model versions."""
    if not raw_rows:
        return []
    dataset_hash = hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    metadata_path = results_dir / "run_metadata.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [row for row in raw_rows if row.get("dataset_hash") == dataset_hash]
    run = next(
        (entry for entry in reversed(metadata.get("runs", [])) if entry.get("dataset_hash") == dataset_hash),
        None,
    )
    if run is None:
        return [row for row in raw_rows if row.get("dataset_hash") == dataset_hash]
    prompt_hash = run.get("prompt_hash")
    signatures = {
        model_id: status.get("model_signature")
        for model_id, status in run.get("model_status", {}).items()
        if isinstance(status, dict) and status.get("model_signature")
    }
    return [
        row for row in raw_rows
        if row.get("dataset_hash") == dataset_hash
        and row.get("prompt_hash") == prompt_hash
        and row.get("model_id") in signatures
        and row.get("model_signature") == signatures[row["model_id"]]
    ]


def render_markdown(result: dict[str, Any], baseline: dict[str, dict[str, float]]) -> str:
    means = result["means"]
    models = sorted({model for model, _, _ in means})
    lines = [
        "# SA-34 analysis: dialect understanding",
        "",
        "Generated by `analyze_sa34.py`. Success is the share of answers meeting the same check as the",
        "SA-33 metric for that task. French values come from the SA-33 run (`results/summary.csv`).",
        "Automatic tags are heuristics; the native-speaker review in `sa34_error_review.csv` is the",
        "reference for the error analysis.",
        "",
    ]
    if not models:
        return "\n".join(lines + ["No SA-34 runs found yet.", ""])
    for model in models:
        lines += [f"## {model}", "", "| Task | " + " | ".join(STYLE_LABELS[s] for s in ("fr", *STYLES)) + " |",
                  "| --- |" + " --- |" * (1 + len(STYLES))]
        for key, label in TASK_LABELS.items():
            cells = [_pct(baseline.get(model, {}).get(key))] + [_pct(means.get((model, s, key))) for s in STYLES]
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        overall = []
        for style in STYLES:
            values = [means[(model, style, k)] for k in TASK_LABELS if (model, style, k) in means]
            overall.append(_pct(sum(values) / len(values)) if values else "n/a")
        fr_values = [v for k, v in baseline.get(model, {}).items() if k in TASK_LABELS]
        fr_overall = _pct(sum(fr_values) / len(fr_values)) if fr_values else "n/a"
        lines.append("| **Average** | " + " | ".join([fr_overall, *overall]) + " |")
        fallback = [_pct(means.get((model, s, "FALLBACK"))) for s in STYLES]
        lines += ["", "Clarification on vague or garbled messages (asks to rephrase): "
                  + ", ".join(f"{STYLE_LABELS[s]} {v}" for s, v in zip(STYLES, fallback)), ""]
        lines += ["| Error tag | " + " | ".join(STYLE_LABELS[s] for s in STYLES) + " |",
                  "| --- |" + " --- |" * len(STYLES)]
        tags = sorted({t.split(":")[0] for s in STYLES for t in result["tags"].get((model, s), {})})
        for tag in tags:
            counts = []
            for style in STYLES:
                counter = result["tags"].get((model, style), Counter())
                counts.append(str(sum(n for t, n in counter.items() if t.split(":")[0] == tag)))
            lines.append(f"| {tag} | " + " | ".join(counts) + " |")
        lines.append("")
    return "\n".join(lines)


def write_review_csv(path: Path, failures: list[dict[str, Any]]) -> None:
    columns = ["prompt_id", "model_id", "language_style", "task", "mirror_of", "repeat", "prompt",
               "response", "auto_tags", "manual_category", "comment"]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(failures)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    args = parser.parse_args(argv)

    raw_path = args.results_dir / "raw_runs.jsonl"
    raw_rows = [json.loads(line) for line in raw_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    raw_rows = _latest_compatible_rows(raw_rows, args.dataset, args.results_dir)
    result = analyse(raw_rows, load_jsonl(args.dataset))
    markdown = render_markdown(result, french_baseline(args.baseline))
    (args.results_dir / "sa34_analysis.md").write_text(markdown, encoding="utf-8")
    write_review_csv(args.results_dir / "sa34_error_review.csv", result["failures"])
    print(f"Wrote {args.results_dir / 'sa34_analysis.md'} and sa34_error_review.csv "
          f"({len(result['failures'])} failed answers to review)")


if __name__ == "__main__":
    main()
