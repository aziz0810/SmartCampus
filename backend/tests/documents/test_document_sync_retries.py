"""SA-50: failed sync jobs are retried (automatically or by hand) without duplicates."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update

from app.config import settings
from app.models.documents import DocumentEvent, DocumentSyncJob
from app.workers import document_sync
from app.workers.document_sync import (
    INTERRUPTED_MESSAGE,
    _claim,
    _finish,
    recover_interrupted_jobs,
    retry_at,
    retry_due_jobs,
)
from tests.documents.test_document_sync_worker import (  # noqa: F401  (fixtures)
    URL,
    DownProvider,
    _act,
    _create,
    _jobs,
    _passages,
    _run,
    ctx,
    sent,
)
from tests.requests.helpers import login, make_candidate, make_staff


@pytest.fixture
def retried(monkeypatch) -> list[int]:
    """Job ids sent again by the beat sweep."""
    calls: list[int] = []
    monkeypatch.setattr(document_sync, "send_sync_jobs", lambda ids: calls.extend(ids))
    return calls


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _make_due(db, job_id: int) -> None:
    db.execute(
        update(DocumentSyncJob)
        .where(DocumentSyncJob.id == job_id)
        .values(next_retry_at=_now() - timedelta(seconds=1))
    )


def _published(client, ctx, pages=(["Frais : 3 500 DT."],)) -> int:
    doc_id = _create(client, ctx, list(pages))
    _act(client, ctx, doc_id, "publish")
    return doc_id


def _retry(client, ctx, doc_id: int, job_id: int, headers=None):
    return client.post(f"{URL}/{doc_id}/sync-jobs/{job_id}/retry", headers=headers or ctx.admin)


# --- automatic retries ----------------------------------------------------------------


def test_temporary_error_is_retried_automatically(client, ctx, db_session, storage, sent, retried):
    doc_id = _published(client, ctx)
    [job] = _jobs(db_session, doc_id)

    assert _run(db_session, job.id, storage, provider=DownProvider) == "failed"
    job = _jobs(db_session, doc_id)[0]
    assert job.last_error == "Service d'embeddings (Ollama) indisponible."
    assert abs((job.next_retry_at - job.finished_at).total_seconds() - 60) < 1
    detail = client.get(f"{URL}/{doc_id}", headers=ctx.admin).json()
    assert detail["sync_jobs"][0]["next_retry_at"] is not None

    assert retry_due_jobs(db_session) == []  # not yet
    _make_due(db_session, job.id)
    assert retry_due_jobs(db_session) == [job.id]
    assert retried == [job.id]
    job = _jobs(db_session, doc_id)[0]
    assert (job.status, job.next_retry_at) == ("pending", None)

    assert _run(db_session, job.id, storage) == "done"
    job = _jobs(db_session, doc_id)[0]
    assert (job.status, job.attempts, job.last_error, job.passages_count) == ("done", 2, None, 1)
    assert len(_passages(db_session, doc_id)) == 1


def test_retry_delays_grow_then_stop(monkeypatch):
    now = _now()
    monkeypatch.setattr(settings, "sync_max_attempts", 5)
    delays = [(retry_at(n, now=now) - now).total_seconds() for n in range(1, 5)]
    assert delays == [60, 300, 900, 3600]
    assert retry_at(5, now=now) is None

    monkeypatch.setattr(settings, "sync_max_attempts", 2)
    assert retry_at(1, now=now) is not None
    assert retry_at(2, now=now) is None


def test_permanent_error_is_not_retried_automatically(client, ctx, db_session, storage, sent, retried):
    doc_id = _published(client, ctx, pages=([], []))  # scanned PDF: no text
    [job] = _jobs(db_session, doc_id)

    assert _run(db_session, job.id, storage) == "failed"
    job = _jobs(db_session, doc_id)[0]
    assert job.last_error.startswith("Extraction du texte impossible")
    assert job.next_retry_at is None
    assert retry_due_jobs(db_session) == []
    assert retried == []


def test_automatic_retries_stop_after_the_last_attempt(
    client, ctx, db_session, storage, sent, retried, monkeypatch
):
    monkeypatch.setattr(settings, "sync_max_attempts", 2)
    doc_id = _published(client, ctx)
    [job] = _jobs(db_session, doc_id)

    assert _run(db_session, job.id, storage, provider=DownProvider) == "failed"
    _make_due(db_session, job.id)
    assert retry_due_jobs(db_session) == [job.id]
    assert _run(db_session, job.id, storage, provider=DownProvider) == "failed"

    job = _jobs(db_session, doc_id)[0]
    assert (job.status, job.attempts, job.next_retry_at) == ("failed", 2, None)
    assert retry_due_jobs(db_session) == []


# --- interrupted jobs -------------------------------------------------------------------


def test_interrupted_job_is_failed_then_retried(client, ctx, db_session, storage, sent, retried):
    old = _published(client, ctx)
    recent = _published(client, ctx)
    [old_job] = _jobs(db_session, old)
    [recent_job] = _jobs(db_session, recent)
    assert _claim(db_session, old_job.id) is not None  # the worker stopped after this
    assert _claim(db_session, recent_job.id) is not None  # still working
    db_session.execute(
        update(DocumentSyncJob)
        .where(DocumentSyncJob.id == old_job.id)
        .values(started_at=_now() - timedelta(hours=1))
    )

    assert recover_interrupted_jobs(db_session, older_than_seconds=1800) == [old_job.id]

    old_job, recent_job = _jobs(db_session, old)[0], _jobs(db_session, recent)[0]
    assert (old_job.status, old_job.last_error) == ("failed", INTERRUPTED_MESSAGE)
    assert old_job.next_retry_at is not None
    assert recent_job.status == "running"

    _make_due(db_session, old_job.id)
    assert retry_due_jobs(db_session) == [old_job.id]
    assert _run(db_session, old_job.id, storage) == "done"
    assert _jobs(db_session, old)[0].attempts == 2


def test_late_result_of_an_interrupted_attempt_is_dropped(client, ctx, db_session, sent, retried):
    doc_id = _published(client, ctx)
    [job] = _jobs(db_session, doc_id)
    first = _claim(db_session, job.id).attempts
    # Declared interrupted, retried, and taken again by another worker meanwhile.
    db_session.execute(
        update(DocumentSyncJob)
        .where(DocumentSyncJob.id == job.id)
        .values(started_at=_now() - timedelta(hours=1))
    )
    recover_interrupted_jobs(db_session, older_than_seconds=1800)
    _make_due(db_session, job.id)
    retry_due_jobs(db_session)
    second = _claim(db_session, job.id).attempts

    assert _finish(db_session, job.id, first, "done", count=7) is False

    job = _jobs(db_session, doc_id)[0]
    assert (job.status, job.attempts, job.passages_count) == ("running", second, None)
    assert _finish(db_session, job.id, second, "done", count=1) is True
    assert _jobs(db_session, doc_id)[0].status == "done"


# --- manual retry (responsable) -----------------------------------------------------------


def test_responsable_retries_a_failed_job(client, ctx, db_session, storage, sent):
    doc_id = _published(client, ctx, pages=([],))  # scanned PDF: permanent error
    [job] = _jobs(db_session, doc_id)
    assert _run(db_session, job.id, storage) == "failed"
    sent.clear()

    response = _retry(client, ctx, doc_id, job.id)

    assert response.status_code == 200, response.text
    [out] = response.json()["sync_jobs"]
    assert (out["id"], out["status"], out["next_retry_at"]) == (job.id, "pending", None)
    assert out["last_error"].startswith("Extraction du texte impossible")  # kept until it runs
    assert sent == [job.id]  # sent after the commit

    again = _retry(client, ctx, doc_id, job.id)  # double click
    assert again.status_code == 409
    assert again.json()["detail"] == "Seul un traitement en échec peut être relancé."
    assert sent == [job.id]


def test_manual_retry_refuses_other_jobs_and_users(client, ctx, db_session, storage, sent):
    doc_id = _published(client, ctx)
    other_id = _published(client, ctx)
    [job] = _jobs(db_session, doc_id)

    assert _retry(client, ctx, doc_id, job.id).status_code == 409  # pending
    assert _run(db_session, job.id, storage) == "done"
    assert _retry(client, ctx, doc_id, job.id).status_code == 409  # done

    missing = _retry(client, ctx, doc_id, 999_999_999)
    assert (missing.status_code, missing.json()["detail"]) == (404, "Traitement introuvable.")
    assert _retry(client, ctx, other_id, job.id).status_code == 404  # job of another document
    assert _retry(client, ctx, 999_999_999, job.id).status_code == 404

    make_staff(db_session, "reader.sync@test.tn", ctx.world.iit, ["academique"])
    make_staff(db_session, "isb.sync@test.tn", ctx.world.isb, ["administration"])
    make_candidate(db_session, "candidate.sync@test.tn")
    db_session.commit()
    assert _retry(client, ctx, doc_id, job.id, login(client, "reader.sync@test.tn")).status_code == 403
    assert _retry(client, ctx, doc_id, job.id, login(client, "candidate.sync@test.tn")).status_code == 403
    assert _retry(client, ctx, doc_id, job.id, login(client, "isb.sync@test.tn")).status_code == 404


def test_retries_create_no_duplicates(client, ctx, db_session, storage, sent, retried):
    doc_id = _published(client, ctx, pages=(["Page 1"], ["Page 2"]))
    [job] = _jobs(db_session, doc_id)
    events_before = db_session.scalar(
        select(func.count()).select_from(DocumentEvent).where(DocumentEvent.document_id == doc_id)
    )

    assert _run(db_session, job.id, storage, provider=DownProvider) == "failed"
    assert _retry(client, ctx, doc_id, job.id).status_code == 200  # by hand...
    assert retry_due_jobs(db_session) == []  # ...so beat does not retry it too
    assert _run(db_session, job.id, storage) == "done"
    assert _run(db_session, job.id, storage) == "skipped"  # a duplicate message

    jobs = _jobs(db_session, doc_id)
    assert [(j.id, j.status, j.attempts) for j in jobs] == [(job.id, "done", 2)]
    assert [p.page_number for p in _passages(db_session, doc_id)] == [1, 2]
    assert db_session.scalar(
        select(func.count()).select_from(DocumentEvent).where(DocumentEvent.document_id == doc_id)
    ) == events_before
