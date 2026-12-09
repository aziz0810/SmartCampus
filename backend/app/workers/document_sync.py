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
newer job queued by SA-48 handles the document.

SA-50, errors and retries. Celery beat sweeps the table every minute:

- a job ``running`` for longer than ``SYNC_RUNNING_TIMEOUT_SECONDS`` was
  interrupted (worker stopped): it becomes ``failed``;
- a job that failed for a temporary reason (Ollama or storage down, worker
  stopped, document changed meanwhile, unknown error) gets ``next_retry_at``
  (after 1, 5, 15 then 60 min); at that time it goes back to ``pending`` and is
  sent again, until it has run ``SYNC_MAX_ATTEMPTS`` times. A permanent reason
  (no text in the file, file or document missing) is not retried by itself;
- a responsable can retry any failed job (``POST .../sync-jobs/{id}/retry``).

No duplicates: a retry reuses the same row, a status only changes from the
expected one (``UPDATE ... WHERE status = ...``), the worker only takes a
``pending`` job, and indexing replaces all the passages of the document. A
worker that was declared interrupted cannot overwrite the newer attempt.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (all tables, so foreign keys resolve in the worker)
from app.llm.base import LLMBadResponseError, LLMTimeoutError, LLMUnavailableError
from app.models.documents import Document, DocumentSyncJob, DocumentVersion
from app.rag.embeddings import EmbeddingProvider
from app.services.document_passages import index_version, remove_document
from app.services.text_extraction import extract_version
from app.storage import FileStorage, StorageUnavailable
from app.workers.celery_app import celery_app
from app.workers.dispatch import PROCESS_TASK, SWEEP_TASK, send_sync_jobs

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 1000
RESEND_BATCH = 100
# Wait before automatic retry n (after attempt n failed); the last one repeats.
RETRY_DELAYS_SECONDS = (60, 5 * 60, 15 * 60, 60 * 60)
INTERRUPTED_MESSAGE = "Traitement interrompu (worker arrêté ou trop long)."

ProviderFactory = Callable[[], EmbeddingProvider]


class ExtractionFailed(Exception):
    pass


class DocumentChanged(Exception):
    """The document changed while it was being indexed."""


# Retrying gives the same result: the file or the document must change first.
PERMANENT_ERRORS: tuple[type[BaseException], ...] = (
    ExtractionFailed,
    LookupError,
    LLMBadResponseError,
)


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
    job.next_retry_at = None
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


def retry_at(attempts: int, *, now: datetime | None = None) -> datetime | None:
    """When to retry a job that failed after ``attempts`` runs (None: no more)."""
    from app.config import settings

    if attempts >= settings.sync_max_attempts:
        return None
    delay = RETRY_DELAYS_SECONDS[min(attempts, len(RETRY_DELAYS_SECONDS)) - 1]
    return (now or _now()) + timedelta(seconds=delay)


def _finish(
    db: Session,
    job_id: int,
    attempt: int,
    status: str,
    *,
    count: int | None = None,
    error: str | None = None,
    next_retry_at: datetime | None = None,
) -> bool:
    """Write the result, only if the job is still this attempt (same commit as the passages)."""
    result = db.execute(
        update(DocumentSyncJob)
        .where(
            DocumentSyncJob.id == job_id,
            DocumentSyncJob.status == "running",
            DocumentSyncJob.attempts == attempt,
        )
        .values(
            status=status,
            passages_count=count,
            last_error=error,
            finished_at=_now(),
            next_retry_at=next_retry_at,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        # Declared interrupted meanwhile: the newer attempt owns the job.
        db.rollback()
        logger.warning("document sync job %s: attempt %s was replaced, result dropped", job_id, attempt)
        return False
    db.commit()
    return True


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
    attempt = job.attempts
    try:
        count = _run(db, job, provider_factory, storage)
    except Exception as exc:
        db.rollback()
        logger.warning("document sync job %s failed: %s", job_id, type(exc).__name__, exc_info=True)
        retry = None if isinstance(exc, PERMANENT_ERRORS) else retry_at(attempt)
        if not _finish(db, job_id, attempt, "failed", error=error_message(exc), next_retry_at=retry):
            return "skipped"
        return "failed"
    if not _finish(db, job_id, attempt, "done", count=count):
        return "skipped"
    return "done"


# --- SA-50: Celery beat sweep ---------------------------------------------------------


def recover_interrupted_jobs(db: Session, *, older_than_seconds: int) -> list[int]:
    """Fail the jobs still ``running`` after ``older_than_seconds`` (worker stopped)."""
    now = _now()
    jobs = list(
        db.scalars(
            select(DocumentSyncJob)
            .where(
                DocumentSyncJob.status == "running",
                DocumentSyncJob.started_at <= now - timedelta(seconds=older_than_seconds),
            )
            .order_by(DocumentSyncJob.id)
            .limit(RESEND_BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    for job in jobs:
        job.status = "failed"
        job.last_error = INTERRUPTED_MESSAGE
        job.finished_at = now
        job.next_retry_at = retry_at(job.attempts, now=now)
    db.commit()
    return [job.id for job in jobs]


def retry_due_jobs(db: Session) -> list[int]:
    """Put back to ``pending`` (and send) the failed jobs whose retry time has come."""
    now = _now()
    ids = list(
        db.scalars(
            update(DocumentSyncJob)
            .where(
                DocumentSyncJob.id.in_(
                    select(DocumentSyncJob.id)
                    .where(DocumentSyncJob.status == "failed", DocumentSyncJob.next_retry_at <= now)
                    .order_by(DocumentSyncJob.id)
                    .limit(RESEND_BATCH)
                    .with_for_update(skip_locked=True)
                ),
                DocumentSyncJob.status == "failed",
            )
            .values(status="pending", next_retry_at=None)
            .returning(DocumentSyncJob.id)
            .execution_options(synchronize_session=False)
        )
    )
    db.commit()
    send_sync_jobs(sorted(ids))
    return sorted(ids)


def resend_pending_jobs(db: Session, *, older_than_seconds: int) -> list[int]:
    """Send again the jobs still pending after ``older_than_seconds`` (lost messages).

    Counted from the last change of the job, so a job just put back to pending
    by a retry is not sent twice.
    """
    limit = _now() - timedelta(seconds=older_than_seconds)
    ids = list(
        db.scalars(
            select(DocumentSyncJob.id)
            .where(DocumentSyncJob.status == "pending", DocumentSyncJob.updated_at <= limit)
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


@celery_app.task(name=SWEEP_TASK)
def sweep_sync_jobs_task() -> dict[str, int]:
    """Every minute (beat): interrupted jobs, lost messages, retries that are due."""
    from app.config import settings
    from app.db import SessionLocal

    with SessionLocal() as db:
        interrupted = recover_interrupted_jobs(
            db, older_than_seconds=settings.sync_running_timeout_seconds
        )
        resent = resend_pending_jobs(db, older_than_seconds=settings.sync_resend_after_seconds)
        retried = retry_due_jobs(db)
    counts = {"interrupted": len(interrupted), "resent": len(resent), "retried": len(retried)}
    if any(counts.values()):
        logger.info("document sync sweep: %s", counts)
    return counts
