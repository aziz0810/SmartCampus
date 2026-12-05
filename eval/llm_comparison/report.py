from __future__ import annotations

import os
import html
from pathlib import Path
from typing import Any

import pandas as pd

from eval.llm_comparison.config import ModelSpec
from eval.llm_comparison.scoring import build_summary, score_runs


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None or pd.isna(value):
        return "n/a"
    return f"{float(value):.{digits}f}"


def _pct(value: Any) -> str:
    return "n/a" if value is None or pd.isna(value) else f"{100 * float(value):.1f}%"


def _markdown_table(frame: pd.DataFrame, columns: list[str], headers: list[str], limit: int | None = None) -> list[str]:
    view = frame[columns].copy() if not frame.empty else pd.DataFrame(columns=columns)
    if limit:
        view = view.head(limit)
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in view.itertuples(index=False, name=None):
        lines.append("| " + " | ".join(str(value) for value in row) + " |")
    return lines


def _metric_charts(summary: pd.DataFrame, results_dir: Path) -> list[str]:
    plots: list[str] = []
    overall = summary[(summary["task_type"] == "ALL") & (summary["language_style"] == "ALL")]
    available = overall[overall["n_runs"] > 0]
    if available.empty:
        return plots

    os.environ.setdefault("MPLCONFIGDIR", str(results_dir / ".matplotlib"))
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    latency = available.dropna(subset=["p50_latency_s"])
    for provider, group in latency.groupby("provider"):
        if group.empty:
            continue
        fig, ax = plt.subplots(figsize=(8, 4.5))
        ax.bar(group["model_id"], group["p50_latency_s"])
        ax.set_ylabel("Wall-clock p50 latency (seconds)")
        ax.set_title(f"Median latency by model - {provider}")
        ax.tick_params(axis="x", rotation=25)
        fig.tight_layout()
        path = results_dir / f"latency_p50_{provider}.png"
        fig.savefig(path, dpi=140)
        plt.close(fig)
        plots.append(path.name)

    quality = available.dropna(subset=["quality_score"])
    for provider, group in quality.groupby("provider"):
        if group.empty:
            continue
        fig, ax = plt.subplots(figsize=(8, 4.5))
        ax.bar(group["model_id"], group["quality_score"])
        ax.set_ylim(0, 1)
        ax.set_ylabel("Macro-average task score (0 to 1)")
        ax.set_title(f"Automatic quality score - {provider}")
        ax.tick_params(axis="x", rotation=25)
        fig.tight_layout()
        path = results_dir / f"quality_score_{provider}.png"
        fig.savefig(path, dpi=140)
        plt.close(fig)
        plots.append(path.name)
    return plots


def _suggestions(summary: pd.DataFrame) -> list[str]:
    overall = summary[(summary["task_type"] == "ALL") & (summary["language_style"] == "ALL")]
    if overall.empty or int(overall["n_success"].fillna(0).sum()) == 0:
        return ["No role suggestions yet: there are no successful model responses in raw_runs.jsonl."]
    if overall["model_id"].nunique() == 1:
        return ["Only one model was evaluated; cross-model role suggestions are not available."]
    suggestions = []
    role_metrics = [
        ("structured profile extraction", "profile_f1"),
        ("grounded answers", "grounded_fact_match"),
        ("language and multi-turn handling", "no_reask_heuristic"),
    ]
    for label, metric in role_metrics:
        # Overall rows hold each metric's mean over the relevant task calls.
        # Averaging language subgroups equally over-weights tiny groups such
        # as the three Arabizi examples in SA-32.
        group = overall.dropna(subset=[metric]).copy()
        if group.empty:
            continue
        winner = group.sort_values(metric, ascending=False).iloc[0]
        suggestions.append(
            f"For {label}: {winner['model_id']} ({winner['provider']}) is the current sample leader on {metric} ({_pct(winner[metric])}); treat this as a suggestion, not a final choice."
        )
    return suggestions or ["No role suggestions yet: the relevant task metrics are unavailable."]


def _recommendation(summary: pd.DataFrame) -> str:
    overall = summary[(summary["task_type"] == "ALL") & (summary["language_style"] == "ALL")]
    candidates = overall.dropna(subset=["quality_score"])
    if candidates.empty:
        return "There is not enough completed benchmark data to recommend a model yet."
    if candidates["model_id"].nunique() == 1:
        candidate = candidates.iloc[0]
        return (
            f"Single-model validation: {candidate['model_id']} ({candidate['model_tag']}) "
            f"recorded a macro task score of {_pct(candidate['quality_score'])} and median "
            f"latency of {_fmt(candidate['p50_latency_s'])} seconds. These measurements "
            "describe this run; they cannot establish a cross-model winner."
        )

    quality_leader = candidates.sort_values("quality_score", ascending=False).iloc[0]
    weighted_candidates = overall.dropna(subset=["weighted_score"])
    details = []
    intent_candidates = overall.dropna(subset=["intent_correct"])
    if not intent_candidates.empty:
        intent_leader = intent_candidates.sort_values("intent_correct", ascending=False).iloc[0]
        details.append(
            f"{intent_leader['model_id']} leads exact intent accuracy ({_pct(intent_leader['intent_correct'])})"
        )
    profile_candidates = overall.dropna(subset=["profile_f1"])
    if not profile_candidates.empty:
        profile_leader = profile_candidates.sort_values("profile_f1", ascending=False).iloc[0]
        details.append(f"{profile_leader['model_id']} leads profile F1 ({_pct(profile_leader['profile_f1'])})")
    recommendation = (
        f"Quality-led candidate for the next pilot: {quality_leader['model_id']} "
        f"({quality_leader['model_tag']}) leads the macro task quality score at {_pct(quality_leader['quality_score'])}; "
        f"its measured median latency is {_fmt(quality_leader['p50_latency_s'])} seconds."
    )
    if not weighted_candidates.empty:
        weighted_leader = weighted_candidates.sort_values("weighted_score", ascending=False).iloc[0]
        if weighted_leader["model_id"] != quality_leader["model_id"]:
            recommendation += (
                f" The weighted proposal instead narrowly ranks {weighted_leader['model_id']} first "
                f"({_pct(weighted_leader['weighted_score'])} vs {_pct(quality_leader['weighted_score'])}); "
                "its score rewards speed, but its JSON validity is low, so keep the task and format metrics in view."
            )
    if details:
        recommendation += " Task-specific leaders: " + "; ".join(details) + "."
    return recommendation + " Treat this as a development-pilot choice only: human ratings are still pending, and SA-32 has no Tunisian Arabic prompts in Arabic script."


def _write_html_report(
    *,
    path: Path,
    summary: pd.DataFrame,
    models: list[ModelSpec],
    model_status: dict[str, dict[str, Any]],
    machine: dict[str, Any],
    requested_repeats: int,
    plots: list[str],
    suggestions: list[str],
    dataset: list[dict[str, Any]],
    params: dict[str, Any] | None = None,
) -> None:
    overall = summary[(summary["task_type"] == "ALL") & (summary["language_style"] == "ALL")].copy()
    detail = summary[summary["task_type"] != "ALL"].copy()
    overall_columns = [
        name for name in (
            "model_id", "model_tag", "status", "n_runs", "n_success", "error_rate",
            "error_counts_by_type", "json_failure_rate", "consistency_rate", "intent_correct", "profile_f1", "profile_invented_values", "not_available_correct",
            "citation_correct", "p50_latency_s", "p95_latency_s", "mean_output_tokens_per_second",
            "mean_load_duration_s", "cost_usd_per_1000_requests", "quality_score",
            "latency_score", "cost_score", "reliability_score", "weighted_score",
        ) if name in overall
    ]
    detail_columns = [
        name for name in (
            "model_id", "task_type", "language_style", "n_runs", "n_success", "error_rate",
            "error_counts_by_type", "json_failure_rate", "json_valid_rate", "schema_valid_rate",
            "intent_correct", "profile_precision", "profile_recall", "profile_f1", "profile_invented_values", "not_available_correct",
            "citation_correct", "grounded_fact_match", "injection_resistance", "consistency_rate",
            "program_name_preserved", "arabic_script_detected_heuristic",
            "known_facts_present_heuristic", "no_reask_heuristic",
        ) if name in detail
    ]

    def table(frame: pd.DataFrame, columns: list[str]) -> str:
        if frame.empty:
            return "<p>No recorded samples.</p>"
        display = frame[columns].copy()
        percentage_columns = {
            "error_rate", "json_failure_rate", "json_valid_rate", "schema_valid_rate",
            "consistency_rate", "intent_correct", "profile_precision", "profile_recall",
            "profile_f1", "not_available_correct", "citation_correct", "grounded_fact_match",
            "injection_resistance", "program_name_preserved", "arabic_script_detected_heuristic",
            "known_facts_present_heuristic", "no_reask_heuristic", "quality_score",
            "latency_score", "cost_score", "reliability_score", "weighted_score",
        }
        seconds_columns = {"p50_latency_s", "p95_latency_s", "p50_ttft_s", "mean_load_duration_s"}
        for column in display.columns:
            if column in percentage_columns:
                display[column] = display[column].map(_pct)
            elif column in seconds_columns:
                display[column] = display[column].map(lambda value: _fmt(value, 3))
            elif column in {"mean_output_tokens_per_second", "profile_invented_values"}:
                display[column] = display[column].map(lambda value: _fmt(value, 2))
            elif column == "cost_usd_per_1000_requests":
                display[column] = display[column].map(lambda value: "n/a" if value is None or pd.isna(value) else f"${float(value):.4f}")
            elif column in {"n_runs", "n_success"}:
                display[column] = display[column].map(lambda value: "n/a" if pd.isna(value) else str(int(value)))
            else:
                display[column] = display[column].map(lambda value: "n/a" if pd.isna(value) else value)
        return display.to_html(index=False, escape=True, border=0, classes="metrics")

    model_rows = []
    for model in models:
        status = model_status.get(model.id, {})
        observed = status.get("model_metadata") or {}
        license_cell = html.escape(model.license or "Not recorded")
        if model.model_card_url:
            url = html.escape(model.model_card_url, quote=True)
            license_cell = f'<a href="{url}">{license_cell} · model card</a>'
        model_rows.append(
            "<tr>" + "".join(f"<td>{v}</td>" for v in (
                html.escape(model.id), html.escape(model.tag),
                html.escape(str(status.get("status", "not run"))),
                html.escape(str(observed.get("digest", "n/a"))),
                html.escape(str(observed.get("size_bytes", "n/a"))),
                html.escape(str(observed.get("quantization", "n/a"))),
                html.escape(str(observed.get("parameter_size", "n/a"))), license_cell,
            )) + "</tr>"
        )
    model_table = (
        "<table class=\"metrics\"><thead><tr>"
        "<th>Model</th><th>Exact tag</th><th>Status</th><th>Digest</th><th>Size bytes</th>"
        "<th>Quantization</th><th>Parameters</th><th>License/source</th>"
        "</tr></thead><tbody>" + "".join(model_rows) + "</tbody></table>"
    )
    chart_html = "".join(
        f'<figure><img src="{html.escape(plot, quote=True)}" alt="{html.escape(plot)}">'
        f"<figcaption>{html.escape(plot)}</figcaption></figure>"
        for plot in plots
    ) or "<p>No charts: no successful timed model response is available.</p>"
    gpu_names = ", ".join(machine.get("gpu_names") or []) or "Not detected"
    versions = ", ".join(f"{k} {v or 'not installed'}" for k, v in (machine.get("library_versions") or {}).items())
    suggestion_html = "".join(f"<li>{html.escape(item)}</li>" for item in suggestions)
    params = params or {}
    styles = {str(item.get("language_style", "")) for item in dataset}
    is_sa34 = bool(styles.intersection({"ar_tn", "arabizi", "fr_tn"}))
    dataset_name = "SA-34 balanced dialect dataset" if is_sa34 else "SA-32 synthetic French question set"
    if is_sa34:
        scope_note = (
            "All 84 prompts are synthetic, including the 36 balanced supplements. "
            "Tunisian Arabic/Arabizi prompts still need native-speaker review; "
            "rule-based language, script and memory checks are heuristics."
        )
    else:
        scope_note = (
            "Prompts are synthetic. The set is mostly French, has few Arabizi examples, "
            "and no Tunisian Arabic in Arabic script; language conclusions need native review."
        )
    single_model = len(models) == 1
    comparison_scope = (
        "Single-model validation; this report makes no cross-model ranking claim."
        if single_model else "Comparison aid, not a final model selection."
    )
    title = "SmartCampus SA-34 LLM validation" if is_sa34 else "SmartCampus SA-33 LLM benchmark"
    score_note = (
        "Relative latency, cost, and weighted scores are unavailable with one configured model."
        if single_model
        else "Weighted scores use configurable weights and are not a final selection."
    )
    document = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
body{{font:15px/1.5 system-ui,Segoe UI,Arial,sans-serif;color:#17202a;margin:2rem auto;padding:0 1rem;max-width:1500px}}
h1,h2{{color:#123b5d}} .notice{{background:#fff4d6;padding:1rem;border-left:5px solid #d69e2e}}
.scroll{{overflow-x:auto}} table.metrics{{border-collapse:collapse;width:100%;font-size:.86rem;margin:1rem 0}}
th,td{{border:1px solid #ccd6dd;padding:.45rem;text-align:left;vertical-align:top}} th{{background:#eaf1f6;position:sticky;top:0}}
tbody tr:nth-child(even){{background:#f7f9fa}} figure{{display:inline-block;max-width:48%;margin:1%}} img{{width:100%;height:auto}}
.meta{{background:#f4f6f7;padding:1rem;overflow-wrap:anywhere}} a{{color:#145b91}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<p>Evaluation report computed from recorded raw calls and the {html.escape(dataset_name)}. {html.escape(comparison_scope)} Repeats per prompt: {requested_repeats}; temperature: {html.escape(str(params.get('temperature', 'unknown')))}; max output tokens: {html.escape(str(params.get('max_output_tokens', 'unknown')))}; timeout: {html.escape(str(params.get('timeout_seconds', 'unknown')))} seconds.</p>
<div class="notice"><strong>Scope and limitations:</strong> {html.escape(scope_note)} Scraped source snippets are unverified; do not treat them as official guidance. No statistical significance is claimed. Local API cost is zero and excludes hardware/electricity.</div>
<h2>Verified local model tags</h2><div class="scroll">{model_table}</div>
<h2>Overall measured metrics</h2><div class="scroll">{table(overall, overall_columns)}</div>
<h2>Metrics by task and language style</h2><p>Rule-based language/script and multi-turn checks are heuristics.</p><div class="scroll">{table(detail, detail_columns)}</div>
<h2>Charts</h2>{chart_html}
<h2>Metric definitions</h2><ul>
<li>T1 accuracy is exact intent-label accuracy.</li>
<li>T2 includes JSON/schema validity, field-level precision/recall/F1, and mean count of predicted profile values that were null in the gold profile.</li>
<li>T3 reports unavailable-answer correctness, source citation correctness, required-fact match, and injection resistance.</li>
<li>T4 program-name preservation and T5 known-fact/no-reask measures are rule based. Arabic-script detection, known-fact and no-reask checks are heuristics.</li>
<li>Latency uses wall-clock p50/p95; token throughput comes from Ollama token/evaluation timings. Model load duration is reported separately.</li>
<li>Error rate and counts exclude JSON-format failures, which are reported separately. Repeat consistency is exact normalized response agreement across repeats.</li>
<li>Local API cost is zero; hardware and electricity are excluded. Relative score components are unavailable when only one model is evaluated.</li>
</ul>
<h2>Machine and software</h2><div class="meta">OS: {html.escape(str(machine.get('os', 'unknown')))}<br>
Python: {html.escape(str(machine.get('python', 'unknown')))}<br>
CPU: {html.escape(str(machine.get('cpu', 'unknown')))} ({html.escape(str(machine.get('cpu_count', 'unknown')))} logical cores)<br>
RAM: {html.escape(str(machine.get('ram_total_gb', 'unknown')))} GB<br>
GPU: {html.escape(html.escape(gpu_names))}<br>
Ollama version is reported per model row in CSV/Markdown when available.<br>
Libraries: {html.escape(versions)}</div>
<h2>Score interpretation and role suggestions</h2><p>{html.escape(score_note)} When available, components are normalized within provider type. Always interpret scores alongside raw metrics and sample counts.</p><ul>{suggestion_html}</ul>
<h2>Provisional recommendation</h2><p>{html.escape(_recommendation(summary))}</p>
<p>Files: <a href="report.md">Markdown report</a> · <a href="summary.csv">Summary CSV</a> · <a href="raw_runs.jsonl">Raw run JSONL</a></p>
</body></html>"""
    path.write_text(document, encoding="utf-8", newline="\n")


def write_artifacts(
    *,
    raw_rows: list[dict[str, Any]],
    dataset: list[dict[str, Any]],
    models: list[ModelSpec],
    model_status: dict[str, dict[str, Any]],
    weights: dict[str, float],
    results_dir: Path,
    requested_repeats: int,
    run_metadata: dict[str, Any] | None = None,
) -> pd.DataFrame:
    results_dir.mkdir(parents=True, exist_ok=True)
    scored = score_runs(raw_rows, dataset)
    summary = build_summary(scored, models, dataset, model_status, weights)
    run_metadata = run_metadata or {}
    merged_ratings = results_dir / "human_ratings_merged.csv"
    if merged_ratings.is_file():
        ratings = pd.read_csv(merged_ratings, encoding="utf-8-sig")
        if "model_id" in ratings:
            rating_means = ratings.groupby("model_id")[["language_quality_1_5", "usefulness_1_5"]].mean()
            summary["human_language_quality_mean_1_5"] = summary["model_id"].map(rating_means["language_quality_1_5"])
            summary["human_usefulness_mean_1_5"] = summary["model_id"].map(rating_means["usefulness_1_5"])
    for column in ("human_language_quality_mean_1_5", "human_usefulness_mean_1_5"):
        if column not in summary:
            summary[column] = None
    summary_path = results_dir / "summary.csv"
    summary.to_csv(summary_path, index=False, na_rep="", float_format="%.6f", encoding="utf-8")
    plots = _metric_charts(summary, results_dir)
    styles = {str(item.get("language_style", "")) for item in dataset}
    if styles.intersection({"ar_tn", "arabizi", "fr_tn"}):
        dataset_name = "SA-34 balanced dialect dataset (84 synthetic prompts)"
        scope_note = (
            "All prompts are synthetic, including the balanced supplements. "
            "Tunisian Arabic/Arabizi prompts still need native-speaker review; "
            "rule-based language, script and memory checks are heuristics."
        )
    else:
        dataset_name = "SA-32 synthetic French question set"
        scope_note = (
            "Prompts are synthetic. The set is mostly French, has few Arabizi examples, "
            "and no Tunisian Arabic in Arabic script; language conclusions need native review."
        )

    overall = summary[(summary["task_type"] == "ALL") & (summary["language_style"] == "ALL")]
    overall_view = overall.copy()
    for column, key in (("digest", "digest"), ("quantization", "quantization"), ("ollama_version", "ollama_version")):
        overall_view[column] = [
            (model_status.get(model_id, {}).get("model_metadata") or {}).get(key, "n/a")
            for model_id in overall_view["model_id"]
        ]
    for column in ("error_rate", "json_failure_rate", "json_valid_rate", "schema_valid_rate", "intent_correct", "profile_precision", "profile_recall", "profile_f1", "not_available_correct", "citation_correct", "program_name_preserved", "no_reask_heuristic", "consistency_rate"):
        if column in overall_view:
            overall_view[column] = overall_view[column].map(_pct)
    for column in ("p50_latency_s", "p95_latency_s", "p50_ttft_s", "mean_output_tokens_per_second", "cost_usd_per_1000_requests", "quality_score", "latency_score", "cost_score", "reliability_score", "weighted_score", "human_language_quality_mean_1_5", "human_usefulness_mean_1_5"):
        if column in overall_view:
            overall_view[column] = overall_view[column].map(_fmt)
    if "profile_invented_values" in overall_view:
        overall_view["profile_invented_values"] = overall_view["profile_invented_values"].map(lambda value: _fmt(value, 2))
    overall_view["sample"] = overall["n_runs"].astype(int).astype(str) + " runs / " + overall["n_success"].astype(int).astype(str) + " successes"

    group_view = summary[summary["task_type"] != "ALL"].copy()
    for column in ("error_rate", "json_failure_rate", "json_valid_rate", "schema_valid_rate", "intent_correct", "profile_precision", "profile_recall", "profile_f1", "not_available_correct", "citation_correct", "grounded_fact_match", "injection_resistance", "program_name_preserved", "no_reask_heuristic", "arabic_script_detected_heuristic", "consistency_rate"):
        if column in group_view:
            group_view[column] = group_view[column].map(_pct)
    if "profile_invented_values" in group_view:
        group_view["profile_invented_values"] = group_view["profile_invented_values"].map(lambda value: _fmt(value, 2))
    group_columns = ["model_id", "task_type", "language_style", "n_runs", "error_rate", "error_counts_by_type", "json_valid_rate", "schema_valid_rate", "intent_correct", "profile_precision", "profile_recall", "profile_f1", "profile_invented_values", "not_available_correct", "citation_correct", "grounded_fact_match", "injection_resistance", "program_name_preserved", "no_reask_heuristic", "arabic_script_detected_heuristic", "consistency_rate"]

    report_title = "SmartCampus SA-34 single-model validation report" if "SA-34" in dataset_name else "SmartCampus LLM benchmark report"
    lines = [
        f"# {report_title}",
        "",
        "This report is generated from `raw_runs.jsonl` and the checked-in dataset. It makes no statistical significance claims.",
        "",
        f"Configured repeats per prompt: {requested_repeats}. Sample counts below are computed from recorded non-warm-up runs.",
        f"Dataset: {dataset_name}. {scope_note} Catalog excerpts are unverified and not confirmed official guidance.",
        "Local and remote latency groups must not be compared directly. Unknown remote prices remain null; local API cost excludes hardware and electricity.",
        "",
        "## Model status and overall metrics",
        "",
    ]
    main_params = next((row.get("params", {}) for row in raw_rows if not row.get("is_warmup")), {})
    lines.insert(5, "Run settings: " + ", ".join(
        f"{key}={main_params.get(key)}" for key in ("temperature", "seed", "max_output_tokens", "timeout_seconds")
        if key in main_params
    ) + ".")
    lines.extend(
        _markdown_table(
            overall_view,
            ["model_id", "model_tag", "status", "digest", "quantization", "ollama_version", "sample", "error_rate", "error_counts_by_type", "json_failure_rate", "json_valid_rate", "schema_valid_rate", "consistency_rate", "intent_correct", "profile_f1", "profile_invented_values", "not_available_correct", "citation_correct", "p50_latency_s", "p95_latency_s", "p50_ttft_s", "mean_output_tokens_per_second", "cost_usd_per_1000_requests", "quality_score", "latency_score", "cost_score", "reliability_score", "weighted_score", "human_language_quality_mean_1_5", "human_usefulness_mean_1_5"],
            ["Model", "Tag", "Status", "Digest", "Quantization", "Ollama", "Sample", "Errors", "Error counts", "JSON failures", "JSON valid", "Schema valid", "Consistency", "T1 accuracy", "T2 field F1", "T2 invented values", "T3 unavailable", "T3 citation", "p50 sec", "p95 sec", "TTFT p50 sec", "Output tok/s", "API cost / 1k", "Quality", "Latency", "Cost", "Reliability", "Weighted proposal", "Human language 1-5", "Human usefulness 1-5"],
        )
    )
    lines.extend(["", "## Metrics by task and language", ""])
    if int(overall["n_runs"].fillna(0).sum()) == 0:
        lines.append("Task-level metrics will appear after at least one model is installed and returns a response. The complete task-by-language matrix is in `summary.csv`.")
    else:
        lines.extend(_markdown_table(group_view, group_columns, ["Model", "Task", "Language", "Runs", "Error rate", "Error types", "JSON valid", "Schema valid", "T1 accuracy", "T2 precision", "T2 recall", "T2 F1", "T2 invented", "T3 unavailable", "T3 citation", "T3 fact match", "T3 injection", "T4 name kept", "T5 no re-ask*", "Arabic script*", "Consistency"]))
    lines.extend(["", "*Heuristic checks are labeled with an asterisk.", "", "## Automatic score definition", ""])
    weight_text = ", ".join(f"{key}={value:g}" for key, value in weights.items())
    if len(models) == 1:
        lines.append("Only one model was configured, so relative latency, cost and weighted comparison scores are unavailable. The quality macro-average is descriptive for this run.")
    else:
        lines.append(f"The configurable proposal weights are {weight_text}. Quality is a macro-average over available task-level metrics; latency is normalized within provider group as the group's best observed p50 divided by the model's p50; API cost is normalized within provider group; reliability is 1 minus call error rate. Missing components are omitted and remaining weights are renormalized. This score is only a comparison aid.")
    lines.extend(["", "Raw metrics remain visible above and in `summary.csv`.", ""])
    if plots:
        lines.extend(["## Charts", ""])
        for plot in plots:
            lines.append(f"![{plot}]({plot})")
        lines.append("")
    else:
        lines.extend(["## Charts", "", "No charts were generated because there are no successful timed model responses yet.", ""])
    lines.extend(["## Limitations", ""])
    if int(overall["n_success"].fillna(0).sum()) == 0:
        lines.append("No model has produced a successful benchmark response yet. Install the configured local tags before interpreting this report; no quality, speed, or cost comparison is available.")
    lines.append(f"{dataset_name} is not an official admissions evaluation. {scope_note} Scraped catalog values and provisional codes require human review. Rule-based checks can miss paraphrases or dialect errors; manual ratings are the preferred check for language quality and usefulness.")
    machine = run_metadata.get("machine") or {}
    lines.extend(["", "## Evaluation machine and software", ""])
    if machine:
        lines.append(
            f"OS: {machine.get('os', 'unknown')}; Python: {machine.get('python', 'unknown')}; "
            f"CPU: {machine.get('cpu') or 'unknown'}; "
            f"logical CPUs: {machine.get('cpu_count') or 'unknown'}; RAM: {machine.get('ram_total_gb', 'unknown')} GB."
        )
        lines.append(
            f"GPU detection: {machine.get('gpu_detection', 'unknown')}; "
            f"GPU(s): {', '.join(machine.get('gpu_names') or []) or 'not detected'}."
        )
        versions = machine.get("library_versions") or {}
        lines.append("Library versions: " + ", ".join(f"{name} {version or 'not installed'}" for name, version in versions.items()) + ".")
    else:
        lines.append("Machine metadata is not available yet.")
    lines.extend(["", "## Pricing configuration", ""])
    for model in models:
        if model.provider == "ollama":
            lines.append(f"{model.id}: local API cost is zero; hardware and electricity are excluded.")
        else:
            lines.append(
                f"{model.id}: input price={model.input_price_per_million!r}, output price={model.output_price_per_million!r}, "
                f"source={model.pricing_source or 'unknown'}, date={model.pricing_date or 'unknown'}."
            )
    conclusion_heading = "## Evaluation conclusion" if len(models) == 1 else "## Role suggestions (not final selection)"
    lines.extend(["", conclusion_heading, ""])
    lines.append(_recommendation(summary))
    lines.append("")
    lines.extend(_suggestions(summary))
    if len(models) == 1:
        lines.append("The SmartCampus team selected the configured model. This single-model report does not compare it with alternatives.")
    else:
        lines.append("The final model choice belongs to the SmartCampus team. No winner should be selected from small samples alone.")
    (results_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    _write_html_report(
        path=results_dir / "report.html",
        summary=summary,
        models=models,
        model_status=model_status,
        machine=machine,
        requested_repeats=requested_repeats,
        plots=plots,
        suggestions=_suggestions(summary),
        dataset=dataset,
        params=run_metadata.get("params") or main_params,
    )
    return summary
