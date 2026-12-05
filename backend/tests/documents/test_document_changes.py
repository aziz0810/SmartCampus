"""SA-48: every document change is logged, and queued for indexing when it matters."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from sqlalchemy import select

from app.models.documents import DocumentEvent, DocumentSyncJob, DocumentVersion
from tests.requests.helpers import World, login, make_staff, seed_world
from tests.storage.files import docx_bytes, pdf_bytes

URL = "/api/v1/admin/documents"


@dataclass
class Ctx:
    world: World
    admin: dict[str, str]
    admin_id: int


@pytest.fixture
def ctx(client, db_session) -> Ctx:
    world = seed_world(db_session)
    admin = make_staff(db_session, "admin.changes@test.tn", world.iit, ["administration"])
    db_session.commit()
    return Ctx(world=world, admin=login(client, "admin.changes@test.tn"), admin_id=admin.id)


def _create(client, ctx: Ctx) -> int:
    response = client.post(
        URL,
        data={"title": "Frais 2026", "category": "frais", "institution_id": str(ctx.world.iit.id)},
        files={"file": ("frais.pdf", pdf_bytes("v1"), "application/pdf")},
        headers=ctx.admin,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _upload(client, ctx: Ctx, doc_id: int, content: bytes):
    response = client.post(
        f"{URL}/{doc_id}/versions",
        files={"file": ("v.docx", content, "application/octet-stream")},
        headers=ctx.admin,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _post(client, ctx: Ctx, doc_id: int, action: str) -> None:
    response = client.post(f"{URL}/{doc_id}/{action}", headers=ctx.admin)
    assert response.status_code == 200, response.text


def _patch(client, ctx: Ctx, doc_id: int, **fields) -> None:
    response = client.patch(f"{URL}/{doc_id}", json=fields, headers=ctx.admin)
    assert response.status_code == 200, response.text


def _jobs(db, doc_id: int) -> list[DocumentSyncJob]:
    return list(
        db.scalars(
            select(DocumentSyncJob)
            .where(DocumentSyncJob.document_id == doc_id)
            .order_by(DocumentSyncJob.id)
        )
    )


def _current_version_id(db, doc_id: int) -> int:
    return db.scalar(
        select(DocumentVersion.id).where(
            DocumentVersion.document_id == doc_id, DocumentVersion.is_current
        )
    )


def test_draft_changes_are_logged_without_jobs(client, ctx, db_session):
    doc_id = _create(client, ctx)
    _patch(client, ctx, doc_id, title="Frais 2026-2027")
    _upload(client, ctx, doc_id, docx_bytes("v2"))

    events = db_session.scalars(
        select(DocumentEvent.event_type).where(DocumentEvent.document_id == doc_id)
    ).all()
    assert sorted(events) == ["created", "updated", "version_added", "version_added"]
    assert _jobs(db_session, doc_id) == []


def test_publish_queues_index_of_current_version(client, ctx, db_session):
    doc_id = _create(client, ctx)
    _post(client, ctx, doc_id, "publish")

    [job] = _jobs(db_session, doc_id)
    event = db_session.get(DocumentEvent, job.event_id)
    assert (job.action, job.status, job.attempts) == ("index", "pending", 0)
    assert job.version_id == _current_version_id(db_session, doc_id)
    assert event.event_type == "published"
    assert event.actor_id == ctx.admin_id
    assert job.started_at is None and job.finished_at is None


def test_full_life_of_a_published_document(client, ctx, db_session):
    doc_id = _create(client, ctx)
    _post(client, ctx, doc_id, "publish")
    v1 = _current_version_id(db_session, doc_id)

    v2 = _upload(client, ctx, doc_id, docx_bytes("v2"))["version"]["id"]
    _upload(client, ctx, doc_id, docx_bytes("v2"))  # same file: unchanged, nothing queued
    _patch(client, ctx, doc_id, category="reglement")
    _patch(client, ctx, doc_id, category="reglement")  # no real change: nothing queued
    _post(client, ctx, doc_id, "withdraw")

    jobs = _jobs(db_session, doc_id)
    assert [(j.action, j.version_id) for j in jobs] == [
        ("index", v1),
        ("reindex", v2),
        ("reindex", v2),
        ("remove", None),
    ]
    events = [db_session.get(DocumentEvent, j.event_id).event_type for j in jobs]
    assert events == ["published", "version_added", "updated", "withdrawn"]
    assert all(j.status == "pending" for j in jobs)


def test_withdrawing_a_draft_queues_nothing(client, ctx, db_session):
    doc_id = _create(client, ctx)
    _post(client, ctx, doc_id, "withdraw")
    assert _jobs(db_session, doc_id) == []


def test_refused_action_leaves_no_event_and_no_job(client, ctx, db_session):
    doc_id = _create(client, ctx)
    _post(client, ctx, doc_id, "publish")
    before = db_session.scalar(
        select(DocumentEvent.id).where(DocumentEvent.document_id == doc_id).order_by(DocumentEvent.id.desc())
    )
    again = client.post(f"{URL}/{doc_id}/publish", headers=ctx.admin)
    assert again.status_code == 409
    after = db_session.scalar(
        select(DocumentEvent.id).where(DocumentEvent.document_id == doc_id).order_by(DocumentEvent.id.desc())
    )
    assert after == before
    assert len(_jobs(db_session, doc_id)) == 1


def test_event_and_job_are_saved_together(client, ctx, db_session, monkeypatch):
    """If the job cannot be written, the change itself is rolled back."""
    from app.services import document_changes

    doc_id = _create(client, ctx)

    def broken_action(*args, **kwargs):
        return ("not-an-action", 1)  # violates the action_allowed check at commit

    monkeypatch.setattr(document_changes, "sync_action", broken_action)
    response = client.post(f"{URL}/{doc_id}/publish", headers=ctx.admin)
    assert response.status_code == 500
    db_session.rollback()

    detail = client.get(f"{URL}/{doc_id}", headers=ctx.admin).json()
    assert detail["status"] == "draft"
    assert [e["event_type"] for e in detail["events"]] == ["created", "version_added"]
    assert _jobs(db_session, doc_id) == []
