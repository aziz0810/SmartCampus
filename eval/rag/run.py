"""SA-58: run the RAG evaluation set against the real pipeline.

The corpus (``corpus.json``) is loaded into PostgreSQL as published documents
of a temporary institution, indexed with the real embedding model (Ollama,
``EMBEDDING_MODEL``), then every question of ``questions.jsonl`` is asked.
Everything created is deleted at the end.

Two measures:

- search: for each chunk size, where the expected page ranks among the
  passages found (hit@1, hit@3, hit@5, MRR), and how well the best score
  separates answerable questions from questions without answer;
- answers (``--answers``, needs the chat model ``LLM_MODEL``): the answer of
  ``answer_question`` (the code behind ``POST /api/v1/rag/answer``) contains
  the expected facts and cites an expected page; a question without answer
  gets the "cannot confirm" reply with no source.

Run from the repository root, with PostgreSQL and Ollama up::

    .\\.venv\\Scripts\\python.exe -m eval.rag.run
    .\\.venv\\Scripts\\python.exe -m eval.rag.run --answers --chunks 1200:200 --top-k 5
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from sqlalchemy import delete, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import app.models  # noqa: E402,F401
from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.llm.factory import create_chat_service  # noqa: E402
from app.models.catalog import Institution  # noqa: E402
from app.models.documents import (  # noqa: E402
    Document,
    DocumentPassage,
    DocumentSection,
    DocumentVersion,
)
from app.rag.factory import create_embedding_provider  # noqa: E402
from app.rag.search import search_passages  # noqa: E402
from app.rag.service import answer_question  # noqa: E402
from app.services.document_passages import index_version  # noqa: E402

from eval.rag.dataset import Question, load_corpus, load_questions, normalize  # noqa: E402

RESULTS_DIR = Path(__file__).resolve().parent / "results"
SEARCH_DEPTH = 10


@dataclass
class Loaded:
    institution_id: int
    code: str
    versions: dict[str, int]  # corpus key -> version id
    doc_keys: dict[int, str]  # document id -> corpus key


# --- corpus in the database ---------------------------------------------------------


def load_into_db(db: Session) -> Loaded:
    code = f"RAGEVAL-{uuid.uuid4().hex[:6]}"
    institution = Institution(code=code, name="Établissement de test (évaluation RAG)")
    db.add(institution)
    db.flush()
    now = datetime.now(timezone.utc)
    versions, doc_keys = {}, {}
    for key, source in load_corpus().items():
        document = Document(
            institution_id=institution.id, title=source.title, category=source.category,
            status="published", published_at=now,
        )
        db.add(document)
        db.flush()
        body = "\n\n".join(p.text for p in source.pages).encode("utf-8")
        version = DocumentVersion(
            document_id=document.id, version_number=1, is_current=True,
            storage_key=f"eval/rag/{code}/{key}.pdf", original_filename=f"{key}.pdf",
            mime_type="application/pdf", size_bytes=len(body),
            checksum_sha256=hashlib.sha256(body).hexdigest(),
            extraction_status="ok", extracted_at=now,
        )
        db.add(version)
        db.flush()
        # The same sections SA-44 extracts from a PDF with one bookmark per page.
        for position, page in enumerate(source.pages, 1):
            db.add(DocumentSection(
                version_id=version.id, position=position, page_number=page.number,
                heading=page.heading, heading_level=1, text=page.text,
            ))
        versions[key], doc_keys[document.id] = version.id, key
    db.commit()
    return Loaded(institution.id, code, versions, doc_keys)


def remove_from_db(db: Session, loaded: Loaded) -> None:
    db.rollback()
    version_ids = list(loaded.versions.values())
    db.execute(delete(DocumentPassage).where(DocumentPassage.version_id.in_(version_ids)))
    db.execute(delete(DocumentSection).where(DocumentSection.version_id.in_(version_ids)))
    db.execute(delete(DocumentVersion).where(DocumentVersion.id.in_(version_ids)))
    db.execute(delete(Document).where(Document.id.in_(list(loaded.doc_keys))))
    db.execute(delete(Institution).where(Institution.id == loaded.institution_id))
    db.commit()


async def index_all(db: Session, loaded: Loaded, provider, chunk_size: int, overlap: int) -> int:
    settings.chunk_size, settings.chunk_overlap = chunk_size, overlap
    total = 0
    for version_id in loaded.versions.values():
        total += await index_version(db, version_id, provider)
    db.commit()
    return total


# --- search ---------------------------------------------------------------------------


def _expected(question: Question) -> set[tuple[str, int]]:
    return {(s.doc, s.page) for s in question.sources}


async def measure_search(db: Session, loaded: Loaded, provider, questions: list[Question]) -> dict:
    rows = []
    for q in questions:
        hits = await search_passages(
            db, provider, q.question, institution_code=loaded.code,
            top_k=SEARCH_DEPTH, min_score=-1.0,
        )
        db.rollback()
        found = [(loaded.doc_keys[h.document_id], h.page_number) for h in hits]
        expected = _expected(q)
        rank = next((i + 1 for i, f in enumerate(found) if f in expected), None)
        rows.append({
            "id": q.id, "answerable": q.answerable, "rank": rank,
            "top_score": round(hits[0].score, 4) if hits else None,
            "top_page": f"{found[0][0]} p.{found[0][1]}" if found else None,
        })

    answerable = [r for r in rows if r["answerable"]]
    without = [r for r in rows if not r["answerable"]]

    def hit(k: int) -> float:
        return sum(r["rank"] is not None and r["rank"] <= k for r in answerable) / len(answerable)

    mrr = sum(1 / r["rank"] for r in answerable if r["rank"]) / len(answerable)
    # Best min_score: answerable questions keep their best passage, the others get none.
    best = (0.0, -1.0)
    for step in range(20, 81):
        threshold = step / 100
        good = sum(r["top_score"] >= threshold for r in answerable) + sum(
            r["top_score"] < threshold for r in without
        )
        best = max(best, (good / len(rows), threshold))
    return {
        "hit@1": round(hit(1), 3), "hit@3": round(hit(3), 3), "hit@5": round(hit(5), 3),
        "mrr": round(mrr, 3),
        "score_answerable_min": min(r["top_score"] for r in answerable),
        "score_without_answer_max": max(r["top_score"] for r in without),
        "best_min_score": best[1], "separation_at_best": round(best[0], 3),
        "misses": [r for r in answerable if r["rank"] is None or r["rank"] > 1],
        "rows": rows,
    }


# --- answers --------------------------------------------------------------------------


async def measure_answers(db: Session, loaded: Loaded, provider, chat, questions: list[Question]) -> dict:
    rows = []
    for q in questions:
        started = time.perf_counter()
        answer = await answer_question(
            db, provider, chat, q.question, institution_code=loaded.code, client_key="rag-eval",
        )
        seconds = time.perf_counter() - started
        text = normalize(answer.text)
        cited = {(loaded.doc_keys[p.document_id], p.page_number) for p in answer.used_passages}
        facts_ok = all(normalize(f) in text for f in q.facts)
        source_ok = bool(cited & _expected(q))
        if q.answerable:
            ok = answer.grounded and facts_ok and source_ok
        else:
            ok = not answer.grounded and not answer.used_passages
        rows.append({
            "id": q.id, "topic": q.topic, "answerable": q.answerable, "ok": ok,
            "grounded": answer.grounded, "facts_ok": facts_ok, "source_ok": source_ok,
            "seconds": round(seconds, 1), "question": q.question, "answer": answer.text,
            "cited": sorted(f"{d} p.{p}" for d, p in cited),
        })
        print(f"  {q.id} {'OK ' if ok else 'BAD'} {seconds:5.1f}s {q.question}", flush=True)

    answerable = [r for r in rows if r["answerable"]]
    without = [r for r in rows if not r["answerable"]]
    by_topic = {}
    for r in rows:
        topic = by_topic.setdefault(r["topic"], [0, 0])
        topic[0] += r["ok"]
        topic[1] += 1
    return {
        "correct_answers": round(sum(r["ok"] for r in answerable) / len(answerable), 3),
        "facts_found": round(sum(r["facts_ok"] for r in answerable) / len(answerable), 3),
        "right_source_cited": round(sum(r["source_ok"] for r in answerable) / len(answerable), 3),
        "answered_with_source": round(sum(r["grounded"] for r in answerable) / len(answerable), 3),
        "refused_without_answer": round(sum(r["ok"] for r in without) / len(without), 3),
        "invented_without_answer": sum(r["grounded"] for r in without),
        "by_topic": {t: f"{ok}/{n}" for t, (ok, n) in sorted(by_topic.items())},
        "seconds_per_answer": round(sum(r["seconds"] for r in rows) / len(rows), 1),
        "rows": rows,
    }


# --- main -----------------------------------------------------------------------------


def _chunk_configs(text: str) -> list[tuple[int, int]]:
    configs = []
    for item in text.split(","):
        size, overlap = item.split(":")
        configs.append((int(size), int(overlap)))
    return configs


async def main_async(args) -> dict:
    questions = load_questions()
    provider = create_embedding_provider()
    chat = create_chat_service() if args.answers else None
    db = SessionLocal()
    loaded = load_into_db(db)
    report = {
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "embedding_model": settings.embedding_model,
        "chat_model": settings.llm_model if args.answers else None,
        "search": {}, "answers": None,
    }
    try:
        for size, overlap in _chunk_configs(args.chunks):
            passages = await index_all(db, loaded, provider, size, overlap)
            result = await measure_search(db, loaded, provider, questions)
            result["passages"] = passages
            report["search"][f"{size}:{overlap}"] = result
            print(f"chunk {size}:{overlap} -> {passages} passages, hit@1 {result['hit@1']}, "
                  f"hit@3 {result['hit@3']}, hit@5 {result['hit@5']}, MRR {result['mrr']}, "
                  f"best min_score {result['best_min_score']} ({result['separation_at_best']})", flush=True)
        if args.answers:
            size, overlap = _chunk_configs(args.chunks)[-1]
            await index_all(db, loaded, provider, size, overlap)
            settings.rag_top_k, settings.rag_min_score = args.top_k, args.min_score
            report["answer_settings"] = {
                "chunk_size": size, "chunk_overlap": overlap,
                "rag_top_k": args.top_k, "rag_min_score": args.min_score,
            }
            report["answers"] = await measure_answers(db, loaded, provider, chat, questions)
            summary = {k: v for k, v in report["answers"].items() if k != "rows"}
            print("answers:", json.dumps(summary, ensure_ascii=False), flush=True)
    finally:
        remove_from_db(db, loaded)
        db.close()
        await provider.close()
        if chat is not None:
            await chat.provider.close()
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--chunks", default="1200:200,600:100,300:50",
                        help="chunk_size:chunk_overlap list to compare (default: %(default)s)")
    parser.add_argument("--answers", action="store_true", help="also measure the answers (chat model)")
    parser.add_argument("--top-k", type=int, default=settings.rag_top_k)
    parser.add_argument("--min-score", type=float, default=settings.rag_min_score)
    parser.add_argument("--out", default=None, help="results file name (in eval/rag/results)")
    args = parser.parse_args()

    report = asyncio.run(main_async(args))
    RESULTS_DIR.mkdir(exist_ok=True)
    name = args.out or f"run-{datetime.now():%Y%m%d-%H%M%S}.json"
    path = RESULTS_DIR / name
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved", path.relative_to(REPO_ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
