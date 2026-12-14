"""Run SA-57 retrieval-only evaluation against the isolated pgvector corpus."""

from __future__ import annotations

import argparse
import asyncio
import csv
import math
import statistics
import sys
import unicodedata
from pathlib import Path
from typing import Any

from eval.rag.sa57.runtime import add_backend_to_path, require_disposable_database
from eval.rag.sa57.validation import load_questions, load_sources, validate_questions

DATASET_PATH = Path(__file__).with_name("dataset") / "sa57_questions.jsonl"
SOURCES_PATH = Path(__file__).with_name("corpus_sources.json")
DEFAULT_RESULTS = Path(__file__).with_name("results")
CSV_FIELDS = [
    "question_id",
    "question",
    "language",
    "category",
    "institution",
    "answerable",
    "expected_document",
    "expected_page",
    "expected_section",
    "expected_keywords",
    "top1_score",
    "retrieval_error",
    "rank",
    "passage_id",
    "document_id",
    "version_id",
    "title",
    "passage_category",
    "source_institution",
    "page_number",
    "section",
    "score",
    "expected_document_match",
    "expected_location_match",
    "passage_text",
]


def _norm(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _source_match(question: dict[str, Any], passage, source_by_id: dict[str, dict]) -> tuple[bool, bool]:
    if not question["answerable"]:
        return False, False
    source = source_by_id[question["expected_document"]]
    document_match = passage.title == source["title"]
    if not document_match:
        return False, False
    if question["expected_page"] is not None:
        location_match = passage.page_number == question["expected_page"]
    elif question["expected_section"]:
        expected = _norm(question["expected_section"])
        location_match = expected in _norm(passage.section or "")
    else:
        location_match = True
    return document_match, location_match


def score_question(question: dict[str, Any], passages: list, source_by_id: dict[str, dict]) -> dict[str, Any]:
    located_ranks: list[int] = []
    document_ranks: list[int] = []
    matching_passages = []
    for rank, passage in enumerate(passages, start=1):
        document_match, location_match = _source_match(question, passage, source_by_id)
        if document_match and not document_ranks:
            document_ranks.append(rank)
        if location_match:
            located_ranks.append(rank)
            matching_passages.append(passage)

    keyword_text = _norm(" ".join(passage.text for passage in matching_passages))
    keywords = question["expected_keywords"]
    return {
        "answerable": question["answerable"],
        "language": question["language"],
        "category": question["category"],
        "hit_rank": located_ranks[0] if located_ranks else None,
        "document_rank": document_ranks[0] if document_ranks else None,
        "keyword_hit": bool(keywords) and all(_norm(keyword) in keyword_text for keyword in keywords),
        "top1_score": passages[0].score if passages else None,
        "no_results": not passages,
    }


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _metric_for_group(rows: list[dict[str, Any]], k: int, rank_key: str) -> str:
    answerable = [row for row in rows if row["answerable"]]
    if not answerable:
        return "—"
    rate = sum(row[rank_key] is not None and row[rank_key] <= k for row in answerable) / len(answerable)
    return f"{rate:.3f}"


def _group_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    answerable = [row for row in rows if row["answerable"]]
    unanswerable = [row for row in rows if not row["answerable"]]
    ranks = [row["hit_rank"] for row in answerable]
    reciprocal = [1.0 / rank if rank else 0.0 for rank in ranks]
    return {
        "total": len(rows),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "hit1": _metric_for_group(rows, 1, "hit_rank"),
        "hit3": _metric_for_group(rows, 3, "hit_rank"),
        "hit5": _metric_for_group(rows, 5, "hit_rank"),
        "document_hit5": _metric_for_group(rows, 5, "document_rank"),
        "mrr": f"{_mean(reciprocal):.3f}" if reciprocal else "—",
        "keyword_hit5": (
            f"{sum(row['keyword_hit'] for row in answerable) / len(answerable):.3f}"
            if answerable
            else "—"
        ),
        "unanswerable_top1": [
            float(row["top1_score"])
            for row in unanswerable
            if row["top1_score"] is not None
        ],
    }


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def build_report(metrics: dict[str, dict[str, Any]], dataset_rows: list[dict[str, Any]], top_k: int) -> str:
    errors = sum(row.get("error") is not None for row in metrics.values())
    all_summary = _group_summary(list(metrics.values()))
    lines = [
        "# SA-57 retrieval evaluation",
        "",
        f"- Questions evaluated: {len(dataset_rows)}",
        f"- Retrieved passages per query: top {top_k}",
        "- Similarity threshold: -1.0 (disabled for this baseline run)",
        f"- Query errors: {errors}",
        "- Hit@k requires the expected document and page/section; document-only hit@5 is reported separately.",
        "- Keyword hit@5 checks all expected keywords in retrieved passages from the expected location.",
        "",
        "## By language",
        "",
        "| Language | Questions | Answerable | Unanswerable | Hit@1 | Hit@3 | Hit@5 | Document hit@5 | MRR | Keyword hit@5 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for language in ("fr", "en", "ar", "arabizi"):
        summary = _group_summary([row for row in metrics.values() if row["language"] == language])
        lines.append(
            f"| {language} | {summary['total']} | {summary['answerable']} | {summary['unanswerable']} "
            f"| {summary['hit1']} | {summary['hit3']} | {summary['hit5']} "
            f"| {summary['document_hit5']} | {summary['mrr']} | {summary['keyword_hit5']} |"
        )

    lines.extend(
        [
            "",
            "## By category",
            "",
            "| Category | Questions | Answerable | Unanswerable | Hit@1 | Hit@3 | Hit@5 | Document hit@5 | MRR | Keyword hit@5 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    category_order = ("admission", "frais", "calendrier", "programme", "reglement", "autre")
    for category in category_order:
        summary = _group_summary([row for row in metrics.values() if row["category"] == category])
        if summary["total"] == 0:
            continue
        lines.append(
            f"| {category} | {summary['total']} | {summary['answerable']} | {summary['unanswerable']} "
            f"| {summary['hit1']} | {summary['hit3']} | {summary['hit5']} "
            f"| {summary['document_hit5']} | {summary['mrr']} | {summary['keyword_hit5']} |"
        )

    scores = all_summary["unanswerable_top1"]
    lines.extend(["", "## Unanswerable top-1 score distribution", ""])
    if scores:
        lines.extend(
            [
                f"- Questions with a top result: {len(scores)} / {all_summary['unanswerable']}",
                f"- Minimum: {min(scores):.4f}",
                f"- Median: {statistics.median(scores):.4f}",
                f"- 90th percentile: {_percentile(scores, 0.9):.4f}",
                f"- Maximum: {max(scores):.4f}",
            ]
        )
    else:
        lines.append("No unanswerable query produced a top result.")
    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            "This is a retrieval baseline, not an answer-quality or final-threshold decision. SA-58 should tune `RAG_MIN_SCORE` against these source-backed hits and inspect the false-positive scores for unanswerable questions.",
            "",
        ]
    )
    return "\n".join(lines)


def _write_csv(path: Path, questions: list[dict[str, Any]], source_by_id: dict[str, dict], results: dict[str, dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for question in questions:
            result = results[question["id"]]
            passages = result["passages"]
            common = {
                "question_id": question["id"],
                "question": question["question"],
                "language": question["language"],
                "category": question["category"],
                "institution": question["institution"],
                "answerable": question["answerable"],
                "expected_document": question["expected_document"] or "",
                "expected_page": question["expected_page"] or "",
                "expected_section": question["expected_section"] or "",
                "expected_keywords": " | ".join(question["expected_keywords"]),
                "top1_score": result["metrics"]["top1_score"] if result["metrics"]["top1_score"] is not None else "",
                "retrieval_error": result["error"] or "",
            }
            if not passages:
                writer.writerow({**common, **{field: "" for field in CSV_FIELDS if field not in common}})
                continue
            for rank, passage in enumerate(passages, start=1):
                document_match, location_match = _source_match(question, passage, source_by_id)
                writer.writerow(
                    {
                        **common,
                        "rank": rank,
                        "passage_id": passage.passage_id,
                        "document_id": passage.document_id,
                        "version_id": passage.version_id,
                        "title": passage.title,
                        "passage_category": passage.category,
                        "source_institution": passage.institution,
                        "page_number": passage.page_number or "",
                        "section": passage.section or "",
                        "score": f"{passage.score:.8f}",
                        "expected_document_match": document_match,
                        "expected_location_match": location_match,
                        "passage_text": passage.text,
                    }
                )


async def _retrieve(questions: list[dict[str, Any]], top_k: int) -> dict[str, dict]:
    add_backend_to_path()
    from app.config import settings
    from app.db import SessionLocal
    from app.llm.base import LLMError
    from app.rag.embeddings import OllamaEmbeddingProvider
    from app.rag.search import search_passages

    require_disposable_database(settings)
    provider = OllamaEmbeddingProvider(
        settings.llm_base_url,
        connect_timeout_seconds=settings.llm_connect_timeout_seconds,
        request_timeout_seconds=settings.llm_timeout_seconds,
    )
    results: dict[str, dict] = {}
    try:
        with SessionLocal() as session:
            for question in questions:
                passages = []
                error = None
                try:
                    # No institution filter: this tests corpus retrieval and
                    # cross-institution false positives as well as recall.
                    passages = await search_passages(
                        session,
                        provider,
                        question["question"],
                        top_k=top_k,
                        min_score=-1.0,
                    )
                except LLMError as exc:
                    error = type(exc).__name__
                except Exception as exc:
                    error = type(exc).__name__
                finally:
                    session.rollback()
                results[question["id"]] = {
                    "passages": passages,
                    "error": error,
                    "metrics": {},
                }
                if error:
                    print(f"{question['id']}: retrieval failed ({error})", file=sys.stderr)
                else:
                    print(f"{question['id']}: {len(passages)} passages")
    finally:
        await provider.close()
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate SA-57 retrieval without calling the chat LLM.")
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--sources", type=Path, default=SOURCES_PATH)
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--limit", type=int, default=None, help="Run only the first N questions as a smoke check.")
    args = parser.parse_args(argv)
    if not 5 <= args.top_k <= 50:
        parser.error("--top-k must be between 5 and 50 so hit@5 is measurable")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be greater than zero")

    sources = load_sources(args.sources)
    questions = load_questions(args.dataset)
    validate_questions(questions, sources)
    if args.limit is not None:
        questions = questions[: args.limit]

    add_backend_to_path()
    from app.config import settings

    require_disposable_database(settings)
    retrieved = asyncio.run(_retrieve(questions, args.top_k))
    source_by_id = sources
    metrics: dict[str, dict[str, Any]] = {}
    for question in questions:
        query_result = retrieved[question["id"]]
        metrics[question["id"]] = score_question(question, query_result["passages"], source_by_id)
        metrics[question["id"]]["error"] = query_result["error"]
        query_result["metrics"] = metrics[question["id"]]

    args.results_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.results_dir / "sa57_retrieval.csv"
    report_path = args.results_dir / "sa57_report.md"
    _write_csv(csv_path, questions, source_by_id, retrieved)
    report_path.write_text(build_report(metrics, questions, args.top_k), encoding="utf-8", newline="\n")
    print(f"CSV report: {csv_path}")
    print(f"Markdown report: {report_path}")
    return 1 if any(result["error"] for result in retrieved.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
