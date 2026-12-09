"""SA-48: record every change of an official document and queue its indexing.

All document actions (SA-41/42) go through :func:`record_change`. In the same
transaction as the action it writes:

- one ``document_event`` row: the history of the document (who, what, when);
- when the change affects the search, one ``pending`` ``document_sync_job``
  that the background processing (SA-49) will pick up.

Both are committed with the action itself, or not at all: a change can never
be saved without its job. Once the transaction is committed, the new job ids
are sent to the Celery worker (SA-49, ``app.workers``); if that fails, the jobs
stay ``pending`` and Celery beat sends them again.

Only published documents are searchable, so drafts never create a job:

==================  ============================  =========================
event               document                      sync job
==================  ============================  =========================
``created``         draft                         none
``published``       published                     ``index`` current version
``version_added``   published                     ``reindex`` new version
``updated``         published                     ``reindex`` current version
``withdrawn``       was published                 ``remove`` (all passages)
any other case                                    none
==================  ============================  =========================
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import Session, SessionTransaction

from app.models.documents import Document, DocumentEvent, DocumentSyncJob, DocumentVersion

_NEW_JOBS = "smartcampus_new_sync_job_ids"  # key in Session.info


def _current_version_id(db: Session, document_id: int) -> int | None:
    return db.scalar(
        select(DocumentVersion.id).where(
            DocumentVersion.document_id == document_id, DocumentVersion.is_current
        )
    )


def sync_action(
    db: Session, document: Document, event_type: str, version_id: int | None
) -> tuple[str, int | None] | None:
    """The (action, version id) to queue after ``event_type``, or None.

    ``document`` is in its new state (after the change).
    """
    if event_type == "withdrawn":
        # published_at stays set after a withdrawal: it tells whether the
        # document was ever in the index.
        return ("remove", None) if document.published_at is not None else None
    if document.status != "published":
        return None
    if event_type == "published":
        return "index", version_id or _current_version_id(db, document.id)
    if event_type == "version_added":
        return "reindex", version_id
    if event_type == "updated":
        return "reindex", _current_version_id(db, document.id)
    return None


def record_change(
    db: Session,
    document: Document,
    event_type: str,
    *,
    actor_id: int | None,
    details: dict[str, Any] | None = None,
    version_id: int | None = None,
) -> DocumentEvent:
    """Add the event (and its sync job when needed) to the current transaction.

    Does not commit: the caller commits together with its own change.
    """
    event = DocumentEvent(
        document_id=document.id,
        version_id=version_id,
        event_type=event_type,
        actor_id=actor_id,
        details=details,
    )
    db.add(event)
    db.flush()  # the job needs event.id

    job = sync_action(db, document, event_type, version_id)
    if job is not None:
        action, job_version_id = job
        if action != "remove" and job_version_id is None:
            # A published document always has a current version (publish
            # refuses a document without file); fail loudly if not.
            raise RuntimeError(f"Document {document.id} has no current version to index.")
        job = DocumentSyncJob(
            event_id=event.id,
            document_id=document.id,
            version_id=job_version_id,
            action=action,
        )
        db.add(job)
        db.flush()
        send_after_commit(db, job.id)
    return event


def send_after_commit(db: Session, job_id: int) -> None:
    """Send the job to the worker once the current transaction is committed."""
    db.info.setdefault(_NEW_JOBS, []).append(job_id)


# --- SA-49: send the new jobs to the worker after the commit -------------------------


@event.listens_for(Session, "after_commit")
def _send_new_jobs(session: Session) -> None:
    job_ids = session.info.pop(_NEW_JOBS, None)
    if job_ids:
        from app.workers.dispatch import send_sync_jobs

        send_sync_jobs(job_ids)


@event.listens_for(Session, "after_soft_rollback")
def _forget_new_jobs(session: Session, previous_transaction: SessionTransaction) -> None:
    # The whole transaction was rolled back: its jobs do not exist.
    if previous_transaction.parent is None:
        session.info.pop(_NEW_JOBS, None)
