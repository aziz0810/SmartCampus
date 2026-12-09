"""SA-49: the background worker turns sync jobs into passages (fake embeddings, no Redis)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.llm.base import LLMUnavailableError
from app.models.catalog import Institution
from app.models.documents import (
    Document,
    DocumentEvent,
    DocumentPassage,
    DocumentSyncJob,
    DocumentVersion,
)
from app.workers import dispatch
from app.workers.document_sync import process_sync_job, resend_pending_jobs
from tests.extraction.samples import make_pdf
from tests.requests.helpers import World, login, make_staff, seed_world

URL = "/api/v1/admin/documents"


class FakeProvider:
    """Embeddings without Ollama: one fixed vector per text."""

    closed = False

    async def embed(self, *, model, texts, batch_size, expected_dimension):
        return [[0.01] * expected_dimension for _ in texts]

    async def close(self):
        FakeProvider.closed = True


class DownProvider:
    async def embed(self, **kwargs):
        raise LLMUnavailableError()


@dataclass
class Ctx:
    world: World
    admin: dict[str, str]


@pytest.fixture
def ctx(client, db_session) -> Ctx:
    world = seed_world(db_session)
    make_staff(db_session, "admin.sync@test.tn", world.iit, ["administration"])
    db_session.commit()
    return Ctx(world=world, admin=login(client, "admin.sync@test.tn"))


@pytest.fixture
def sent(monkeypatch) -> list[int]:
    """Job ids handed to Celery (nothing really sent)."""
    calls: list[int] = []
    monkeypatch.setattr(dispatch, "send_sync_jobs", lambda ids: calls.extend(ids) or len(calls))
    return calls


def _create(client, ctx, pages) -> int:
    response = client.post(
        URL,
        data={"title": "Frais 2026", "category": "frais", "institution_id": str(ctx.world.iit.id)},
        files={"file": ("frais.pdf", make_pdf(pages), "application/pdf")},
        headers=ctx.admin,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _act(client, ctx, doc_id: int, action: str) -> None:
    response = client.post(f"{URL}/{doc_id}/{action}", headers=ctx.admin)
    assert response.status_code == 200, response.text


def _jobs(db, doc_id: int) -> list[DocumentSyncJob]:
    db.expire_all()
    return list(
        db.scalars(
            select(DocumentSyncJob).where(DocumentSyncJob.document_id == doc_id).order_by(DocumentSyncJob.id)
        )
    )


def _passages(db, doc_id: int) -> list[DocumentPassage]:
    return list(
        db.scalars(
            select(DocumentPassage)
            .join(DocumentVersion, DocumentVersion.id == DocumentPassage.version_id)
            .where(DocumentVersion.document_id == doc_id)
            .order_by(DocumentPassage.chunk_index)
        )
    )


def _run(db, job_id, storage, provider=FakeProvider) -> str:
    return process_sync_job(db, job_id, provider_factory=provider, storage=storage)


# --- the full path ------------------------------------------------------------------


def test_published_document_is_indexed_then_removed(client, ctx, db_session, storage, sent):
    doc_id = _create(client, ctx, [["Frais d'inscription : 3 500 DT par an."], ["Paiement en deux fois."]])
    _act(client, ctx, doc_id, "publish")
    [job] = _jobs(db_session, doc_id)
    assert sent == [job.id]  # handed to Celery after the commit

    assert _run(db_session, job.id, storage) == "done"

    passages = _passages(db_session, doc_id)
    assert [p.page_number for p in passages] == [1, 2]
    assert "3 500 DT" in passages[0].text
    assert passages[0].embedding_model == settings.embedding_model
    job = _jobs(db_session, doc_id)[0]
    assert (job.status, job.attempts, job.passages_count, job.last_error) == ("done", 1, 2, None)
    assert job.started_at is not None and job.finished_at >= job.started_at
    assert FakeProvider.closed

    detail = client.get(f"{URL}/{doc_id}", headers=ctx.admin).json()
    assert detail["current_version"]["extraction_status"] == "ok"
    assert [(j["action"], j["status"], j["passages_count"]) for j in detail["sync_jobs"]] == [
        ("index", "done", 2)
    ]

    _act(client, ctx, doc_id, "withdraw")
    remove = _jobs(db_session, doc_id)[-1]
    assert remove.action == "remove"
    assert _run(db_session, remove.id, storage) == "done"
    assert _passages(db_session, doc_id) == []
    assert _jobs(db_session, doc_id)[-1].passages_count == 2  # passages removed


def test_a_job_is_processed_only_once(client, ctx, db_session, storage, sent):
    doc_id = _create(client, ctx, [["Texte"]])
    _act(client, ctx, doc_id, "publish")
    [job] = _jobs(db_session, doc_id)
    assert _run(db_session, job.id, storage) == "done"
    assert _run(db_session, job.id, storage) == "skipped"
    assert _run(db_session, 999_999_999, storage) == "skipped"
    assert _jobs(db_session, doc_id)[0].attempts == 1
    assert len(_passages(db_session, doc_id)) == 1


def test_new_version_replaces_the_passages(client, ctx, db_session, storage, sent):
    doc_id = _create(client, ctx, [["Ancien tarif : 3 000 DT."]])
    _act(client, ctx, doc_id, "publish")
    index = _jobs(db_session, doc_id)[0]
    assert _run(db_session, index.id, storage) == "done"

    response = client.post(
        f"{URL}/{doc_id}/versions",
        files={"file": ("v2.pdf", make_pdf([["Nouveau tarif : 3 500 DT."]]), "application/pdf")},
        headers=ctx.admin,
    )
    assert response.status_code == 201
    reindex = _jobs(db_session, doc_id)[-1]
    assert (reindex.action, reindex.version_id) == ("reindex", response.json()["version"]["id"])

    assert _run(db_session, reindex.id, storage) == "done"
    assert [p.text for p in _passages(db_session, doc_id)] == ["Nouveau tarif : 3 500 DT."]


# --- out-of-date jobs ---------------------------------------------------------------


def test_job_for_an_old_version_indexes_nothing(client, ctx, db_session, storage, sent):
    doc_id = _create(client, ctx, [["Version 1"]])
    _act(client, ctx, doc_id, "publish")
    client.post(
        f"{URL}/{doc_id}/versions",
        files={"file": ("v2.pdf", make_pdf([["Version 2"]]), "application/pdf")},
        headers=ctx.admin,
    )
    old, new = _jobs(db_session, doc_id)

    assert _run(db_session, old.id, storage) == "done"
    assert _jobs(db_session, doc_id)[0].passages_count is None
    assert _passages(db_session, doc_id) == []

    assert _run(db_session, new.id, storage) == "done"
    assert [p.text for p in _passages(db_session, doc_id)] == ["Version 2"]


def test_index_job_of_a_withdrawn_document_indexes_nothing(client, ctx, db_session, storage, sent):
    doc_id = _create(client, ctx, [["Texte"]])
    _act(client, ctx, doc_id, "publish")
    _act(client, ctx, doc_id, "withdraw")
    index, remove = _jobs(db_session, doc_id)
    assert _run(db_session, index.id, storage) == "done"
    assert _run(db_session, remove.id, storage) == "done"
    assert _passages(db_session, doc_id) == []
    assert [j.passages_count for j in _jobs(db_session, doc_id)] == [None, 0]


# --- failures -----------------------------------------------------------------------


def test_ollama_down_fails_the_job_and_keeps_old_passages(client, ctx, db_session, storage, sent):
    doc_id = _create(client, ctx, [["Version 1"]])
    _act(client, ctx, doc_id, "publish")
    assert _run(db_session, _jobs(db_session, doc_id)[0].id, storage) == "done"
    client.patch(f"{URL}/{doc_id}", json={"title": "Frais 2026-2027"}, headers=ctx.admin)
    reindex = _jobs(db_session, doc_id)[-1]

    assert _run(db_session, reindex.id, storage, provider=DownProvider) == "failed"

    job = _jobs(db_session, doc_id)[-1]
    assert (job.status, job.attempts, job.passages_count) == ("failed", 1, None)
    assert job.last_error == "Service d'embeddings (Ollama) indisponible."
    assert job.finished_at is not None
    assert [p.text for p in _passages(db_session, doc_id)] == ["Version 1"]  # search still works


def test_scanned_document_fails_with_the_extraction_reason(client, ctx, db_session, storage, sent):
    doc_id = _create(client, ctx, [[], []])  # no text layer at all
    _act(client, ctx, doc_id, "publish")
    [job] = _jobs(db_session, doc_id)

    assert _run(db_session, job.id, storage) == "failed"

    job = _jobs(db_session, doc_id)[0]
    assert job.last_error.startswith("Extraction du texte impossible : Pages sans texte : 1, 2")
    detail = client.get(f"{URL}/{doc_id}", headers=ctx.admin).json()
    assert detail["current_version"]["extraction_status"] == "failed"
    assert detail["sync_jobs"][0]["status"] == "failed"
    assert _passages(db_session, doc_id) == []


def test_missing_file_fails_the_job(client, ctx, db_session, storage, sent):
    doc_id = _create(client, ctx, [["Texte"]])
    _act(client, ctx, doc_id, "publish")
    storage.objects.clear()
    [job] = _jobs(db_session, doc_id)
    assert _run(db_session, job.id, storage) == "failed"
    assert _jobs(db_session, doc_id)[0].last_error == (
        "Extraction du texte impossible : Fichier introuvable dans le stockage."
    )


# --- sending jobs to Celery -----------------------------------------------------------


def test_drafts_send_nothing(client, ctx, sent):
    doc_id = _create(client, ctx, [["Texte"]])
    client.patch(f"{URL}/{doc_id}", json={"title": "Autre"}, headers=ctx.admin)
    assert sent == []


def test_rolled_back_jobs_are_not_sent(client, ctx, db_session, sent):
    from app.services.document_changes import record_change

    doc_id = _create(client, ctx, [["Texte"]])
    _act(client, ctx, doc_id, "publish")
    sent.clear()
    document = db_session.get(Document, doc_id)
    record_change(db_session, document, "updated", actor_id=None, details={})
    db_session.rollback()
    db_session.commit()
    assert sent == []


def test_jobs_are_sent_by_task_name(monkeypatch):
    from app.workers.celery_app import celery_app

    calls = []
    monkeypatch.setattr(settings, "celery_broker_url", "redis://redis:6379/0")
    monkeypatch.setattr(celery_app, "send_task", lambda name, args, **k: calls.append((name, args)))
    assert dispatch.send_sync_jobs([7, 8]) == 2
    assert calls == [("documents.process_sync_job", [7]), ("documents.process_sync_job", [8])]


def test_broker_down_does_not_break_the_request(monkeypatch):
    from app.workers.celery_app import celery_app

    def refuse(*args, **kwargs):
        raise ConnectionRefusedError("redis down")

    monkeypatch.setattr(settings, "celery_broker_url", "redis://127.0.0.1:1/0")
    monkeypatch.setattr(celery_app, "send_task", refuse)
    assert dispatch.send_sync_jobs([1, 2]) == 0


def test_without_broker_nothing_is_sent(monkeypatch):
    from app.workers.celery_app import celery_app

    calls = []
    monkeypatch.setattr(settings, "celery_broker_url", None)
    monkeypatch.setattr(celery_app, "send_task", lambda *a, **k: calls.append(a))
    assert dispatch.send_sync_jobs([1]) == 0
    assert calls == []


def test_beat_resends_pending_jobs(client, ctx, db_session, storage, sent, monkeypatch):
    from app.workers import document_sync

    resent: list[int] = []
    monkeypatch.setattr(document_sync, "send_sync_jobs", lambda ids: resent.extend(ids))
    doc_id = _create(client, ctx, [["Texte"]])
    _act(client, ctx, doc_id, "publish")
    [job] = _jobs(db_session, doc_id)

    assert job.id in resend_pending_jobs(db_session, older_than_seconds=0)
    assert job.id in resent

    _run(db_session, job.id, storage)
    resent.clear()
    assert job.id not in resend_pending_jobs(db_session, older_than_seconds=0)
    assert job.id not in resent


# --- two workers ----------------------------------------------------------------------


def test_job_locked_by_another_worker_is_skipped(pg_engine):
    """Real commits (no rolled-back test transaction): two connections must see the job."""
    code = f"SA49-{uuid.uuid4().hex[:8]}"
    with Session(pg_engine) as setup:
        institution = Institution(code=code, name="Institution de test SA-49")
        setup.add(institution)
        setup.flush()
        document = Document(institution_id=institution.id, title="Test", category="autre")
        setup.add(document)
        setup.flush()
        version = DocumentVersion(
            document_id=document.id, version_number=1, is_current=True,
            storage_key=f"documents/test/{code}.pdf", original_filename="t.pdf",
            mime_type="application/pdf", size_bytes=10, checksum_sha256="0" * 64,
        )
        setup.add(version)
        setup.flush()
        event = DocumentEvent(document_id=document.id, version_id=version.id, event_type="published")
        setup.add(event)
        setup.flush()
        job = DocumentSyncJob(event_id=event.id, document_id=document.id, version_id=version.id, action="index")
        setup.add(job)
        setup.commit()
        ids = (institution.id, document.id, version.id, event.id, job.id)
    institution_id, document_id, version_id, event_id, job_id = ids
    try:
        with pg_engine.connect() as other_worker:
            other_tx = other_worker.begin()
            other_worker.execute(
                text("SELECT id FROM document_sync_job WHERE id = :id FOR UPDATE"), {"id": job_id}
            )
            with Session(pg_engine) as worker:
                assert process_sync_job(worker, job_id, provider_factory=FakeProvider) == "skipped"
            other_tx.rollback()
        with Session(pg_engine) as check:
            job = check.get(DocumentSyncJob, job_id)
            assert (job.status, job.attempts) == ("pending", 0)
    finally:
        with Session(pg_engine) as cleanup:
            cleanup.execute(delete(DocumentSyncJob).where(DocumentSyncJob.id == job_id))
            cleanup.execute(delete(DocumentEvent).where(DocumentEvent.id == event_id))
            cleanup.execute(delete(DocumentVersion).where(DocumentVersion.id == version_id))
            cleanup.execute(delete(Document).where(Document.id == document_id))
            cleanup.execute(delete(Institution).where(Institution.id == institution_id))
            cleanup.commit()
            assert cleanup.scalar(select(func.count()).select_from(Institution).where(Institution.code == code)) == 0
