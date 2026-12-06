# SmartCampus demo catalog seed

## Load scraped IIT source data only

`load_scraped_catalog.py` loads only rows emitted by the IIT scraper from
[`iit_scraped_catalog.json`](iit_scraped_catalog.json). It is idempotent and
updates by the catalog's natural keys. It refuses to replace a matching row
already marked as demo data, does not delete rows, and never creates fictional
programs, tuition fees, admission rules, users, or other records. Scraped rows
are stored with `is_demo=false` and their source URL, consultation date, and
`needs_review=true` in `source_note`.

The current file contains 1 institution, 13 formations, 13 specialties, and 7
subject labels. It contains no program, program-subject, or tuition-fee rows,
because the scraper did not find the explicit academic year, duration, semester,
credit, and fee details required by those tables. Missing facts are left empty.

Run from the repository root in PowerShell:

```powershell
Set-Location .\backend
..\.venv\Scripts\python.exe -m seed.load_scraped_catalog --dry-run
..\.venv\Scripts\python.exe -m seed.load_scraped_catalog
```

The dry run validates the source and reports planned inserts/updates, then rolls
back its transaction. The regular command applies all rows in one transaction
and refuses to run when `APP_ENV` is production. It uses the current
`APP_DB_*` settings and never needs or changes `DEMO_USER_PASSWORD`.

The loader does not run Alembic. Apply the database migrations separately if
you need the latest schema before using newer APIs.

## Demo seed

`demo_catalog.json` is a curated development seed composed from
[`iit_scraped_catalog.json`](iit_scraped_catalog.json) plus explicitly fictional
examples. The loader uses the existing SA-17 tables and does not create or
alter schema objects.

## Provenance

| Data | Contents | Database marking |
|---|---|---|
| Public IIT scrape | 13 formations, their general specialties, and 7 subject labels | `is_demo=false`; `source_note` retains the URL/date and says `needs_review=true`. These scraped facts have not been independently verified. |
| Synthetic catalog | One additional IIT preparatory formation, one ISB placeholder, 6 example programs, 8 example subjects, 40 subject mappings, and 5 example tuition fees | `is_demo=true`; `source_note` says the records are fictitious. No ISB curriculum or fee is asserted. |
| Staff accounts | Five example staff accounts and one inactive interview-officer account | `@example.com` emails; passwords are Argon2 hashes generated from `DEMO_USER_PASSWORD`. |

`institution`, `role`, and `app_user` do not have provenance columns in the
current schema. Names and emails in those rows are clearly marked as demo data.
No personal contact details or real account data are included. The raw scrape
file is left unchanged.

The importer preserves the scraper's text; it does not repair spelling,
encoding, or factual errors. Review the scraped content before presenting it as
verified institutional guidance.

## Configure and run (PowerShell, from the repository root)

Set a local demo password in the ignored `.env` file. Use a long development-only
value; it is not included in the seed JSON or tracked source. `.env.example`
contains the variable name.

```powershell
Set-Location .\backend
..\.venv\Scripts\Activate.ps1
python seed\validate_seed.py
python -m seed.load_demo_data --dry-run
python -m seed.load_demo_data
```

The loader rejects production `APP_ENV`, validates before connecting, and wraps
all upserts in one transaction. A dry run prints the prospective row counts and
rolls everything back. Re-running the regular command updates rows by their
natural keys; it does not duplicate them, delete rows, or reset an existing
account's password. Demo user passwords are set only when each account is first
created.

An existing database may still have the older nullable definitions for
`duration_semesters`, `semester`, `credits`, and `amount` until Alembic reaches
head. This seed supplies all four values either way. The loader does not run
Alembic; schema upgrades remain separate from the seed ticket.

## Tests

```powershell
python -m pytest tests\seed -v
```

Validation tests run without PostgreSQL. Loader integration tests use one
transaction and always roll it back; they skip with a reason if the local SA-17
database or its tables are unavailable.
