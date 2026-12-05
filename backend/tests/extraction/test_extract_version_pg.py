"""SA-44: extract_version saves sections and the extraction status (PostgreSQL)."""

from __future__ import annotations

import io
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import Institution
from app.models.documents import Document, DocumentSection, DocumentVersion
from app.services.document_files import store_document_file
from app.services.text_extraction import extract_version
from app.storage import StorageUnavailable
from app.storage.memory import MemoryStorage
from tests.extraction.samples import make_docx, make_pdf
from tests.models.pg_helpers import connect_or_skip


@pytest.fixture(scope="module")
def engine():
    engine = connect_or_skip()
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine) -> Iterator[Session]:
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def storage() -> MemoryStorage:
    return MemoryStorage()


@pytest.fixture
def document(db: Session) -> Document:
    institution = Institution(code="SA44-TEST", name="Institution de test SA-44")
    db.add(institution)
    db.flush()
    document = Document(institution_id=institution.id, title="Règlement IIT", category="reglement")
    db.add(document)
    db.commit()
    return document


def _upload(db, document, storage, data: bytes, name: str) -> DocumentVersion:
    return store_document_file(db, document.id, io.BytesIO(data), name, storage=storage).version


def _sections(db, version_id: int) -> list[DocumentSection]:
    return list(
        db.scalars(
            select(DocumentSection)
            .where(DocumentSection.version_id == version_id)
            .order_by(DocumentSection.position)
        )
    )


def test_pdf_version_is_extracted(db, document, storage):
    version = _upload(db, document, storage, make_pdf([["Admission"], [], ["Frais : 3 500 DT"]]), "r.pdf")
    assert version.extraction_status == "pending"

    version = extract_version(db, version.id, storage)

    assert version.extraction_status == "partial"
    assert version.extraction_note == "Pages sans texte : 2 (document scanné ?)."
    assert version.extracted_at is not None
    sections = _sections(db, version.id)
    assert [(s.position, s.page_number, s.text) for s in sections] == [
        (1, 1, "Admission"),
        (2, 3, "Frais : 3 500 DT"),
    ]


def test_docx_version_is_extracted(db, document, storage):
    docx = make_docx([("h1", "Article 1"), ("p", "Texte de l'article.")])
    version = extract_version(db, _upload(db, document, storage, docx, "r.docx").id, storage)
    assert version.extraction_status == "ok"
    assert version.extraction_note is None
    [section] = _sections(db, version.id)
    assert (section.heading, section.heading_level, section.page_number, section.text) == (
        "Article 1",
        1,
        None,
        "Texte de l'article.",
    )


def test_running_again_replaces_sections(db, document, storage):
    version = _upload(db, document, storage, make_pdf([["Page 1"], ["Page 2"]]), "r.pdf")
    extract_version(db, version.id, storage)
    first_ids = {s.id for s in _sections(db, version.id)}

    extract_version(db, version.id, storage)

    sections = _sections(db, version.id)
    assert [s.position for s in sections] == [1, 2]
    assert not first_ids & {s.id for s in sections}


def test_failed_extraction_removes_old_sections(db, document, storage):
    version = _upload(db, document, storage, make_pdf([["Page 1"]]), "r.pdf")
    extract_version(db, version.id, storage)
    storage.delete(version.storage_key)

    version = extract_version(db, version.id, storage)

    assert version.extraction_status == "failed"
    assert version.extraction_note == "Fichier introuvable dans le stockage."
    assert _sections(db, version.id) == []


def test_only_this_version_is_touched(db, document, storage):
    v1 = _upload(db, document, storage, make_pdf([["Ancienne version"]]), "v1.pdf")
    v2 = _upload(db, document, storage, make_pdf([["Nouvelle version"]]), "v2.pdf")
    extract_version(db, v1.id, storage)
    extract_version(db, v2.id, storage)
    assert [s.text for s in _sections(db, v1.id)] == ["Ancienne version"]
    assert [s.text for s in _sections(db, v2.id)] == ["Nouvelle version"]


def test_unknown_version(db, storage):
    with pytest.raises(LookupError):
        extract_version(db, 999_999_999, storage)


class DownStorage(MemoryStorage):
    def read(self, key: str) -> bytes:
        raise StorageUnavailable("SeaweedFS est arrêté.")


def test_storage_down_changes_nothing(db, document, storage):
    version = _upload(db, document, storage, make_pdf([["Page 1"]]), "r.pdf")
    with pytest.raises(StorageUnavailable):
        extract_version(db, version.id, DownStorage())
    db.rollback()
    db.refresh(version)
    assert version.extraction_status == "pending"
    assert version.extracted_at is None
