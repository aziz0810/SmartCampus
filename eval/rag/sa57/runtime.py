"""Shared runtime setup for the SA-57 corpus and retrieval commands."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = REPO_ROOT / "backend"


def add_backend_to_path() -> None:
    backend = str(BACKEND_ROOT)
    if backend not in sys.path:
        sys.path.insert(0, backend)


def require_disposable_database(settings) -> None:
    """Refuse accidental use of the project database or a remote host."""
    database = settings.app_db_name.casefold()
    host = settings.db_host.casefold()
    if database != "smartcampus_rag_eval":
        raise RuntimeError(
            "SA-57 commands only run against the dedicated smartcampus_rag_eval database. "
            "Set APP_DB_NAME=smartcampus_rag_eval first."
        )
    if host not in {"localhost", "127.0.0.1"}:
        raise RuntimeError("SA-57 commands only run against a local PostgreSQL host.")
