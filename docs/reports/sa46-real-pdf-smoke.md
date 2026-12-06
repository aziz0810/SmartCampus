# SA-46 real-PDF indexing smoke run

- Run time: 2026-12-06 16:24:14 +01:00
- Source PDF: `Conception/SmartCampus AI — 3. API et règles d'accès.pdf`
- Source SHA-256: `f41e408c2df40acc88031390eb505fa32bc392058e05e82e4cf8d0789915db0f`
- SA-44 input: a local FileStorage adapter supplied the original PDF bytes to extract_version; SeaweedFS was not part of this smoke run.
- Database: disposable PostgreSQL 16 / pgvector database; no project database or persistent volume was used.
- Extension: created by the temporary PostgreSQL administrator, matching `db/init/01-init.sh`; the application role then applied migrations.
- Extraction: `ok`; 6 sections; 6514 characters.
- Ollama embedding model: `bge-m3` (1024 dimensions).
- CLI output: `version 1: 7 passages indexed`
- Database query: `7|1024|1024|bge-m3|7` (passages | minimum dimension | maximum dimension | model | rows with page citations).
- Result: **PASS** — 7 rows were stored, every vector is 1024-dimensional, and PDF page metadata is present.
- Cleanup: the disposable PostgreSQL container was removed after recording this report.
