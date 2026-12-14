# SA-57 retrieval question set

This dataset measures passage retrieval only. It contains 60 questions: 42
answerable (70%) and 18 deliberately unanswerable. Each answerable item names a
verified source and its PDF page; French, English, Arabic and Tunisian Arabizi
are balanced at 15 items each. Arabizi wording is marked for native-speaker
review in `notes`.

## Corpus and provenance

`corpus_sources.json` is the complete allowlist for the evaluation corpus. It
pins four public IIT PDFs by URL and SHA-256: admission criteria DC-SC-17, the
2024 student guide, the 2024-2025 internal regulation and the 2025 ARSI study
plan. These rows use `is_demo=false`. PDF files are not committed; the corpus
builder checks robots.txt, uses the configured `SCRAPER_CONTACT_EMAIL` user
agent, waits at least two seconds between requests and refuses changed hashes.
Text is extracted with the existing SA-44 extractor and passed through the
scraper's privacy sanitizer before it is inserted into the evaluation DB.

No official ISB source was available in the repository or the reviewed corpus.
ISB-specific questions therefore have no expected document or keywords. The
repository's existing scraped IIT catalog is excluded because its rows are
marked `needs_review` and the checked-in text contains replacement characters.
The tuition amounts in the student guide are historical; questions that use
them explicitly refer to the 2024 guide and must not be interpreted as current
prices. Exact 2026-2027 fees and calendar dates are intentionally unanswerable.

## Prepare an isolated local corpus

From the repository root, ensure the ignored `.env` contains the existing
`POSTGRES_SUPERUSER_PASSWORD`, `APP_DB_USER`, `APP_DB_PASSWORD` and
`SCRAPER_CONTACT_EMAIL` settings. The SA-57 Compose file creates a separate
PostgreSQL 16 + pgvector container on loopback port 5434; it does not use the
project `smartcampus` database.

```powershell
docker compose --env-file .env -p smartcampus-rag-eval -f eval/rag/sa57/docker-compose.yml up -d --wait
$env:DB_HOST = "127.0.0.1"
$env:DB_PORT = "5434"
$env:APP_DB_NAME = "smartcampus_rag_eval"
python -m eval.rag.sa57.prepare_corpus
```

`prepare_corpus` refuses any other database name or a non-local host. It runs
Alembic migrations, seeds only the pinned official PDFs, and invokes the
existing `app.rag.index_cli` implementation. Downloaded PDF bytes stay in
memory; the evaluation database stores page text and passages only.

If port 5434 is occupied, set `RAG_EVAL_DB_PORT` when starting Compose and use
the same port in `DB_PORT`. The app DB username and password come from the root
`.env`; no production `DATABASE_URL` is introduced.

## Validate and run retrieval

The dataset validation tests need no database or Ollama:

```powershell
python -m pytest eval/rag/sa57/tests -q
```

Retrieval uses the configured Ollama embedding model (default `bge-m3`) but
never calls the chat LLM. Install/start Ollama and the embedding model, then
run from the repository root with the same database environment variables:

```powershell
ollama pull bge-m3
python -m eval.rag.sa57.run_retrieval
```

For a short smoke run, add `--limit 5`. The runner searches with `min_score=-1`
so the current `RAG_MIN_SCORE` cannot hide potential matches. It writes
`eval/rag/results/sa57_retrieval.csv` with the question and top-k passage text,
metadata and scores, plus `eval/rag/results/sa57_report.md`. The report groups
strict expected-document-and-page hit@1/3/5, document-only hit@5, MRR and
keyword hit@5 by language and category. It also reports the unanswerable
top-1 score distribution. No threshold is selected here; SA-58 uses these
results for that decision.

The disposable database can be removed without affecting the project DB:

```powershell
docker compose --env-file .env -p smartcampus-rag-eval -f eval/rag/sa57/docker-compose.yml down -v
```
