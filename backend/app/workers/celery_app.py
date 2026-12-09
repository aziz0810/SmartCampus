"""SA-49: the Celery application (Redis broker).

Run from ``backend/`` (Linux/Docker; on Windows add ``--pool=solo``)::

    celery -A app.workers.celery_app worker --loglevel=info --concurrency=1
    celery -A app.workers.celery_app beat --loglevel=info

The jobs themselves live in PostgreSQL (``document_sync_job``): a Celery
message only carries a job id, so a lost message never loses work. Every
minute beat sweeps the table: jobs still pending are sent again, interrupted
jobs are failed, and failed jobs whose retry time has come are retried (SA-50).
"""

from __future__ import annotations

from celery import Celery

from app.config import settings

celery_app = Celery(
    "smartcampus",
    # "memory://" keeps imports working without Redis (tests, CI); nothing is
    # ever sent there because dispatching is off when CELERY_BROKER_URL is empty.
    broker=settings.celery_broker_url or "memory://",
    include=["app.workers.document_sync"],
)
celery_app.conf.update(
    task_ignore_result=True,
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    # One job at a time per worker process: embeddings are heavy for Ollama.
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    # The API sends messages: fail fast if Redis is down instead of blocking
    # the request (the job stays pending and beat sends it later).
    broker_connection_timeout=2,
    broker_transport_options={"socket_connect_timeout": 2, "socket_timeout": 5},
    beat_schedule={
        "sweep-document-sync-jobs": {
            "task": "documents.sweep_sync_jobs",
            "schedule": 60.0,
        },
    },
)
