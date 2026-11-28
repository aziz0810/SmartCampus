import pandas as pd

from eval.llm_comparison.config import ModelSpec
from eval.llm_comparison.report import _suggestions, write_artifacts


def test_report_records_not_installed_model_without_inventing_scores(tmp_path):
    model = ModelSpec(id="phi3", provider="ollama", tag="phi3")
    dataset = [{
        "id": "t4-01", "synthetic": True, "task_type": "T4", "language_style": "fr",
        "expected": {"required_literal": "Name"},
    }]
    summary = write_artifacts(
        raw_rows=[], dataset=dataset, models=[model],
        model_status={"phi3": {"status": "not_installed", "tag": "phi3"}},
        weights={"quality": 0.4, "latency": 0.2, "cost": 0.2, "reliability": 0.2},
        results_dir=tmp_path, requested_repeats=3,
        run_metadata={"machine": {"os": "test", "python": "3.13", "library_versions": {}}},
    )
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert summary.iloc[0]["status"] == "not_installed"
    assert summary.iloc[0]["n_success"] == 0
    assert "phi3" in report and "not_installed" in report
    assert "No model has produced a successful benchmark response yet" in report
    assert "No charts were generated" in report
    assert (tmp_path / "summary.csv").is_file()
    html_report = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "SmartCampus SA-33 LLM benchmark" in html_report
    assert "phi3" in html_report and "not_installed" in html_report
    assert "NaN" not in html_report and "nan" not in html_report


def test_role_suggestions_use_overall_task_metric_not_equal_language_means():
    summary = pd.DataFrame([
        {"model_id": "model-a", "provider": "ollama", "task_type": "ALL", "language_style": "ALL", "n_success": 10,
         "profile_f1": 0.8, "grounded_fact_match": 0.6, "no_reask_heuristic": 0.7},
        {"model_id": "model-b", "provider": "ollama", "task_type": "ALL", "language_style": "ALL", "n_success": 10,
         "profile_f1": 0.7, "grounded_fact_match": 0.8, "no_reask_heuristic": 0.6},
        {"model_id": "model-a", "provider": "ollama", "task_type": "T2", "language_style": "arabizi", "n_success": 2,
         "profile_f1": 0.0, "grounded_fact_match": None, "no_reask_heuristic": None},
        {"model_id": "model-b", "provider": "ollama", "task_type": "T2", "language_style": "arabizi", "n_success": 2,
         "profile_f1": 1.0, "grounded_fact_match": None, "no_reask_heuristic": None},
    ])

    suggestions = _suggestions(summary)

    assert "model-a" in suggestions[0]
    assert "model-b" in suggestions[1]

