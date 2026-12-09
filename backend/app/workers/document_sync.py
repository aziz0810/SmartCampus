"""SA-49: process document sync jobs in the background (extraction -> passages -> vectors).

A job (``document_sync_job``, created by SA-48) is processed once:

1. claim it: lock the row (``FOR UPDATE SKIP LOCKED``); only a ``pending`` job
   is taken, so two workers never run the same job. It becomes ``running``,
   ``attempts`` + 1;
2. ``index`` / ``reindex``: extract the text if not done yet (SA-44), then
   embed the passages and replace the document's passages (SA-45/46);
   ``remove``: delete all the document's passages (SA-46);
3. ``done`` with ``passages_count`` (indexed, or removed for ``remove``), or
   ``failed`` with ``last_error`` in French. The passages and the ``done``
   status are committed together.

A job that is out of date (its version is no longer the current one, or the
document is no longer published) is ``done`` without indexing anything: the
newer job queued by SA-48 handles the document. Retrying failed jobs is SA-50.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (all tables, so foreign keys resolve in the worker)
from app.llm.base import LLMBadResponseError, LLMTimeoutError, LLMUnavailableError
from app.models.documents import Document, DocumentSyncJob, DocumentVersion
from app.rag.embeddings import EmbeddingProvider
from app.services.document_passages import index_version, remove_document
from app.services.text_extraction import extract_version
from app.storage import FileStorage, StorageUnavailable
from app.workers.celery_app import celery_app
from app.workers.dispatch import PROCESS_TASK, send_sync_jobs

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 1000
RESEND_BATCH = 100

ProviderFactory = Callable[[], EmbeddingProvider]


class ExtractionFailed(Exception):
    pass


class DocumentChanged(Exception):
    """The document changed while it was being indexed."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def error_message(exc: BaseException) -> str:
    """A short French reason for ``last_error`` (no stack trace, no secrets)."""
    if isinstance(exc, ExtractionFailed):
        message = f"Extraction du texte impossible : {exc}"
    elif isinstance(exc, StorageUnavailable):
        message = "Stockage des fichiers indisponible."
    elif isinstance(exc, LLMTimeoutError):
        message = "Le service d'embeddings (Ollama) n'a pas répondu à temps."
    elif isinstance(exc, LLMUnavailableError):
        message = "Service d'embeddings (Ollama) indisponible."
    elif isinstance(exc, LLMBadResponseError):
        message = "Réponse invalide du service d'embeddings."
    elif isinstance(exc, DocumentChanged):
        message = "Le document a changé pendant l'indexation."
    elif isinstance(exc, LookupError):
        message = "Document ou version introuvable."
    else:
        message = f"Erreur inattendue ({type(exc).__name__})."
    return message[:MAX_ERROR_LENGTH]


# --- one job ------------------------------------------------------------------------


def _claim(db: Session, job_id: int) -> DocumentSyncJob | None:
    job = db.execute(
        select(DocumentSyncJob)
        .where(DocumentSyncJob.id == job_id)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if job is None or job.status != "pending":
        db.rollback()  # taken by another worker, already processed, or unknown
        return None
    job.status = "running"
    job.attempts += 1
    job.started_at = _now()
    job.finished_at = None
    job.last_error = None
    db.commit()
    return job


async def _index(db: Session, version_id: int, provider_factory: ProviderFactory) -> int:
    provider = provider_factory()
    try:
        return await index_version(db, version_id, provider)
    except ValueError as exc:  # re-checked under lock by SA-46
        raise DocumentChanged() from exc
    finally:
        close = getattr(provider, "close", None)
        if close is not None:
            await close()


def _run(
    db: Session,
    job: DocumentSyncJob,
    provider_factory: ProviderFactory,
    storage: FileStorage | None,
) -> int | None:
    """Do the work of the job; return the passage count (None: out of date)."""
    if job.action == "remove":
        return remove_document(db, job.document_id)

    document = db.get(Document, job.document_id)
    version = db.get(DocumentVersion, job.version_id) if job.version_id else None
    if document is None or version is None:
        raise LookupError(job.id)
    if document.status != "published" or not version.is_current:
        return None  # a newer job (SA-48) takes care of the document

    if version.extraction_status == "pending":
        version = extract_version(db, version.id, storage)  # commits the sections
    if version.extraction_status == "failed":
        raise ExtractionFailed(version.extraction_note or "aucun texte.")
    return asyncio.run(_index(db, version.id, provider_factory))


def _finish(db: Session, job_id: int, status: str, *, count: int | None = None, error: str | None = None) -> None:
    job = db.get(DocumentSyncJob, job_id, populate_existing=True)
    job.status = status
    job.passages_count = count
    job.last_error = error
    job.finished_at = _now()
    db.commit()


def process_sync_job(
    db: Session,
    job_id: int,
    *,
    provider_factory: ProviderFactory,
    storage: FileStorage | None = None,
) -> str:
    """Process one job; return ``done``, ``failed`` or ``skipped`` (not pending)."""
    job = _claim(db, job_id)
    if job is None:
        return "skipped"
    try:
        count = _run(db, job, provider_factory, storage)
        _finish(db, job_id, "done", count=count)  # same commit as the passages
    except Exception as exc:
        db.rollback()
        logger.warning("document sync job %s failed: %s", job_id, type(exc).__name__, exc_info=True)
        _finish(db, job_id, "failed", error=error_message(exc))
        return "failed"
    return "done"


def resend_pending_jobs(db: Session, *, older_than_seconds: int) -> list[int]:
    """Send again the jobs still pending after ``older_than_seconds`` (lost messages)."""
    limit = _now() - timedelta(seconds=older_than_seconds)
    ids = list(
        db.scalars(
            select(DocumentSyncJob.id)
            .where(DocumentSyncJob.status == "pending", DocumentSyncJob.created_at <= limit)
            .order_by(DocumentSyncJob.id)
            .limit(RESEND_BATCH)
        )
    )
    db.rollback()
    send_sync_jobs(ids)
    return ids


# --- Celery tasks -------------------------------------------------------------------


def _ollama_provider() -> EmbeddingProvider:
    from app.config import settings
    from app.rag.embeddings import OllamaEmbeddingProvider

    return OllamaEmbeddingProvider(
        settings.llm_base_url,
        connect_timeout_seconds=settings.llm_connect_timeout_seconds,
        request_timeout_seconds=settings.llm_timeout_seconds,
    )


@celery_app.task(name=PROCESS_TASK)
def process_sync_job_task(job_id: int) -> str:
    from app.db import SessionLocal

    with SessionLocal() as db:
        result = process_sync_job(db, job_id, provider_factory=_ollama_provider)
    logger.info("document sync job %s: %s", job_id, result)
    return result


@celery_app.task(name="documents.resend_pending_sync_jobs")
def resend_pending_sync_jobs_task() -> int:
    from app.config import settings
    from app.db import SessionLocal

    with SessionLocal() as db:
        ids = resend_pending_jobs(db, older_than_seconds=settings.sync_resend_after_seconds)
    if ids:
        logger.info("resent %d pending document sync jobs", len(ids))
    return len(ids)
