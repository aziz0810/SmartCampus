"""SA-49: send document sync jobs to Celery once their transaction is committed."""

from __future__ import annotations

import logging
from collections.abc import Iterable

from app.config import settings

logger = logging.getLogger(__name__)

PROCESS_TASK = "documents.process_sync_job"
# SA-50: beat sweep (interrupted jobs, lost messages, automatic retries).
SWEEP_TASK = "documents.sweep_sync_jobs"


def send_sync_jobs(job_ids: Iterable[int]) -> int:
    """Queue each job id for the worker; return how many were sent.

    Never raises: if Redis cannot be reached the jobs simply stay ``pending``
    in PostgreSQL and Celery beat sends them again later.
    """
    ids = list(job_ids)
    if not ids or not settings.celery_broker_url:
        return 0
    # By task name: the API process does not need to import the worker code.
    from app.workers.celery_app import celery_app

    sent = 0
    for job_id in ids:
        try:
            celery_app.send_task(PROCESS_TASK, args=[job_id], retry=False)
        except Exception as exc:  # broker down: beat will resend
            logger.warning(
                "document sync job %s not sent to Celery (%s); it stays pending",
                job_id,
                type(exc).__name__,
            )
        else:
            sent += 1
    return sent
