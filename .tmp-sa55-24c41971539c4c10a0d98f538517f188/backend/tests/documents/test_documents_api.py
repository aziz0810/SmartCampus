"""SA-41: official-document API (add, read, edit, new version, publish, withdraw)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from sqlalchemy import select

from app.models.documents import Document
from app.storage import StorageUnavailable
from app.storage.memory import MemoryStorage
from tests.requests.helpers import World, login, make_candidate, make_staff, seed_world
from tests.storage.files import docx_bytes, pdf_bytes

URL = "/api/v1/admin/documents"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@dataclass
class Ctx:
    world: World
    admin: dict[str, str]  # administration on IIT
    director: dict[str, str]  # direction on IIT
    reader: dict[str, str]  # academique on IIT: read only
    isb_admin: dict[str, str]  # administration on ISB only
    candidate: dict[str, str]


@pytest.fixture
def ctx(client, db_session) -> Ctx:
    world = seed_world(db_session)
    make_staff(db_session, "admin.docs@test.tn", world.iit, ["administration"])
    make_staff(db_session, "director.docs@test.tn", world.iit, ["direction"])
    make_staff(db_session, "reader.docs@test.tn", world.iit, ["academique"])
    make_staff(db_session, "isb.docs@test.tn", world.isb, ["administration"])
    make_candidate(db_session, "candidate.docs@test.tn")
    db_session.commit()
    return Ctx(
        world=world,
        admin=login(client, "admin.docs@test.tn"),
        director=login(client, "director.docs@test.tn"),
        reader=login(client, "reader.docs@test.tn"),
        isb_admin=login(client, "isb.docs@test.tn"),
        candidate=login(client, "candidate.docs@test.tn"),
    )


def _create(client, ctx: Ctx, headers=None, *, content=None, name="Criteres_admission.pdf", **fields):
    data = {
        "title": "Critères d'admission 2026",
        "category": "admission",
        "institution_id": ctx.world.iit.id,
        "formation_id": ctx.world.ingenieur.id,
        **fields,
    }
    data = {k: str(v) for k, v in data.items() if v is not None}
    files = {"file": (name, content if content is not None else pdf_bytes("v1"), "application/pdf")}
    return client.post(URL, data=data, files=files, headers=ctx.admin if headers is None else headers)


def _upload(client, ctx: Ctx, document_id: int, content: bytes, headers=None, name="v.pdf"):
    return client.post(
        f"{URL}/{document_id}/versions",
        files={"file": (name, content, "application/octet-stream")},
        headers=ctx.admin if headers is None else headers,
    )


def _event_types(body) -> list[str]:
    return [e["event_type"] for e in body["events"]]


# --- the full life of a document ------------------------------------------------


def test_document_life_cycle(client, ctx, storage):
    created = _create(client, ctx)
    assert created.status_code == 201, created.text
    doc = created.json()
    doc_id = doc["id"]
    assert doc["status"] == "draft"
    assert doc["title"] == "Critères d'admission 2026"
    assert doc["formation_id"] == ctx.world.ingenieur.id
    assert doc["current_version"]["version_number"] == 1
    assert doc["current_version"]["original_filename"] == "Criteres_admission.pdf"
    assert _event_types(doc) == ["created", "version_added"]
    assert len(storage.objects) == 1

    # read
    detail = client.get(f"{URL}/{doc_id}", headers=ctx.reader)
    assert detail.status_code == 200
    assert [v["version_number"] for v in detail.json()["versions"]] == [1]

    # edit: only the sent fields change, and the change is logged
    edited = client.patch(f"{URL}/{doc_id}", json={"title": "Critères 2026-2027", "formation_id": None},
                          headers=ctx.director)
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["title"] == "Critères 2026-2027"
    assert body["formation_id"] is None
    assert body["category"] == "admission"
    changes = body["events"][-1]["details"]["changes"]
    assert changes == {
        "title": {"from": "Critères d'admission 2026", "to": "Critères 2026-2027"},
        "formation_id": {"from": ctx.world.ingenieur.id, "to": None},
    }

    # new version, then the same file again
    v2 = _upload(client, ctx, doc_id, docx_bytes("v2"), name="criteres.docx")
    assert v2.status_code == 201, v2.text
    assert v2.json()["unchanged"] is False
    assert v2.json()["version"]["version_number"] == 2
    assert v2.json()["version"]["mime_type"] == DOCX
    same = _upload(client, ctx, doc_id, docx_bytes("v2"))
    assert same.status_code == 200
    assert same.json() == {**v2.json(), "unchanged": True}

    # publish
    published = client.post(f"{URL}/{doc_id}/publish", headers=ctx.admin)
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["status"] == "published"
    assert body["published_at"] is not None
    assert body["events"][-1]["details"] == {"version_number": 2}
    assert client.post(f"{URL}/{doc_id}/publish", headers=ctx.admin).status_code == 409

    # a published document can still receive a new version
    assert _upload(client, ctx, doc_id, pdf_bytes("v3")).json()["version"]["version_number"] == 3

    # withdraw: final, but nothing is erased
    withdrawn = client.post(f"{URL}/{doc_id}/withdraw", headers=ctx.admin)
    assert withdrawn.status_code == 200
    body = withdrawn.json()
    assert body["status"] == "withdrawn"
    assert body["withdrawn_at"] is not None
    assert len(body["versions"]) == 3
    assert len(storage.objects) == 3
    assert _event_types(body) == [
        "created", "version_added", "updated", "version_added", "published", "version_added", "withdrawn",
    ]
    assert client.post(f"{URL}/{doc_id}/withdraw", headers=ctx.admin).status_code == 409
    assert client.post(f"{URL}/{doc_id}/publish", headers=ctx.admin).status_code == 409
    assert client.patch(f"{URL}/{doc_id}", json={"title": "x"}, headers=ctx.admin).status_code == 409
    assert _upload(client, ctx, doc_id, pdf_bytes("v4")).status_code == 409


def test_draft_can_be_withdrawn(client, ctx):
    doc_id = _create(client, ctx).json()["id"]
    response = client.post(f"{URL}/{doc_id}/withdraw", headers=ctx.admin)
    assert response.status_code == 200
    assert response.json()["events"][-1]["details"] == {"previous_status": "draft"}
    assert response.json()["published_at"] is None


def test_edit_without_change_logs_nothing(client, ctx):
    doc = _create(client, ctx).json()
    response = client.patch(f"{URL}/{doc['id']}", json={"title": doc["title"]}, headers=ctx.admin)
    assert response.status_code == 200
    assert _event_types(response.json()) == ["created", "version_added"]


# --- access rules ---------------------------------------------------------------------


def test_only_authorised_accounts_can_write(client, ctx):
    assert _create(client, ctx, ctx.reader).status_code == 403
    assert _create(client, ctx, ctx.candidate).status_code == 403
    assert _create(client, ctx, ctx.isb_admin).status_code == 403  # not their institution
    assert _create(client, ctx, {}).status_code == 401
    assert _create(client, ctx, ctx.director).status_code == 201

    doc_id = _create(client, ctx).json()["id"]
    assert client.patch(f"{URL}/{doc_id}", json={"title": "x"}, headers=ctx.reader).status_code == 403
    assert client.post(f"{URL}/{doc_id}/publish", headers=ctx.reader).status_code == 403
    assert client.post(f"{URL}/{doc_id}/withdraw", headers=ctx.reader).status_code == 403
    assert _upload(client, ctx, doc_id, pdf_bytes("x"), headers=ctx.reader).status_code == 403


def test_other_institution_sees_nothing(client, ctx):
    doc_id = _create(client, ctx).json()["id"]
    assert client.get(f"{URL}/{doc_id}", headers=ctx.isb_admin).status_code == 404
    assert client.post(f"{URL}/{doc_id}/publish", headers=ctx.isb_admin).status_code == 404
    listed = client.get(URL, headers=ctx.isb_admin).json()
    assert listed["total"] == 0
    assert client.get(f"{URL}/{doc_id}", headers=ctx.candidate).status_code == 403


def test_list_filters_and_pages(client, ctx):
    first = _create(client, ctx, title="Admission", category="admission").json()
    _create(client, ctx, title="Frais", category="frais", formation_id=None, content=pdf_bytes("fees"))
    client.post(f"{URL}/{first['id']}/publish", headers=ctx.admin)

    everything = client.get(URL, headers=ctx.reader).json()
    assert everything["total"] == 2
    assert all(item["current_version"] is not None for item in everything["items"])

    published = client.get(URL, params={"status": "published"}, headers=ctx.reader).json()
    assert [d["title"] for d in published["items"]] == ["Admission"]
    fees = client.get(URL, params={"category": "frais"}, headers=ctx.reader).json()
    assert [d["title"] for d in fees["items"]] == ["Frais"]
    page = client.get(URL, params={"size": 1, "page": 2}, headers=ctx.reader).json()
    assert page["total"] == 2 and len(page["items"]) == 1
    assert client.get(URL, params={"status": "unknown"}, headers=ctx.reader).status_code == 422


# --- refused input --------------------------------------------------------------------


def test_refused_files_create_nothing(client, ctx, db_session, storage, monkeypatch):
    assert _create(client, ctx, content=b"MZ not a pdf").status_code == 415
    monkeypatch.setattr("app.services.document_files.max_upload_bytes", lambda: 10)
    assert _create(client, ctx).status_code == 413
    assert db_session.scalars(select(Document)).all() == []
    assert storage.objects == {}


@pytest.mark.parametrize(
    "fields",
    [
        {"category": "inconnue"},
        {"title": "   "},
        {"language": "x"},
    ],
)
def test_invalid_fields(client, ctx, fields):
    assert _create(client, ctx, **fields).status_code == 422


def test_formation_must_belong_to_the_institution(client, ctx):
    response = _create(client, ctx, formation_id=ctx.world.isb_formation.id)
    assert response.status_code == 422
    doc_id = _create(client, ctx).json()["id"]
    patched = client.patch(f"{URL}/{doc_id}", json={"formation_id": ctx.world.isb_formation.id},
                           headers=ctx.admin)
    assert patched.status_code == 422
    assert client.patch(f"{URL}/{doc_id}", json={"title": None}, headers=ctx.admin).status_code == 422
    assert client.patch(f"{URL}/{doc_id}", json={"status": "published"}, headers=ctx.admin).status_code == 422


def test_unknown_document(client, ctx):
    assert client.get(f"{URL}/999999999", headers=ctx.admin).status_code == 404
    assert _upload(client, ctx, 999999999, pdf_bytes()).status_code == 404


# --- download link and storage problems -------------------------------------------------


def test_temporary_download_link(client, ctx):
    doc = _create(client, ctx).json()
    version_id = doc["current_version"]["id"]
    response = client.get(f"{URL}/{doc['id']}/versions/{version_id}/download", headers=ctx.reader)
    assert response.status_code == 200
    assert response.json()["expires_in_seconds"] == 300
    assert response.json()["url"].startswith("memory://documents/")

    other = _create(client, ctx, content=pdf_bytes("other")).json()
    wrong = client.get(f"{URL}/{other['id']}/versions/{version_id}/download", headers=ctx.reader)
    assert wrong.status_code == 404
    hidden = client.get(f"{URL}/{doc['id']}/versions/{version_id}/download", headers=ctx.isb_admin)
    assert hidden.status_code == 404


class _DownStorage(MemoryStorage):
    def save(self, *args, **kwargs):
        raise StorageUnavailable("SeaweedFS is down")


def test_storage_down_answers_503_and_creates_nothing(client, ctx, db_session):
    from app.api.documents import get_file_storage
    from app.main import app

    app.dependency_overrides[get_file_storage] = lambda: _DownStorage()
    assert _create(client, ctx).status_code == 503
    assert db_session.scalars(select(Document)).all() == []
