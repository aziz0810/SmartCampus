"""SA-42: storing document files as versions (PostgreSQL + memory storage)."""

import io
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.catalog import Institution
from app.models.documents import Document, DocumentEvent, DocumentVersion
from app.services.document_files import (
    DOCX_MIME,
    PDF_MIME,
    DocumentNotWritable,
    FileTooLarge,
    UnsupportedFileType,
    store_document_file,
)
from app.storage import StorageUnavailable
from app.storage.memory import MemoryStorage
from tests.models.pg_helpers import connect_or_skip
from tests.storage.files import docx_bytes, pdf_bytes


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
    institution = Institution(code="SA42-TEST", name="Institution de test SA-42")
    db.add(institution)
    db.flush()
    document = Document(institution_id=institution.id, title="Admission IIT", category="admission")
    db.add(document)
    db.commit()  # the service's own rollbacks must not remove this setup
    return document


def _versions(db: Session, document: Document) -> list[DocumentVersion]:
    return list(
        db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document.id)
            .order_by(DocumentVersion.version_number)
        )
    )


def test_first_upload_creates_version_1(db, document, storage):
    content = pdf_bytes("v1")
    result = store_document_file(
        db, document.id, io.BytesIO(content), "Criteres_admission.pdf", storage=storage
    )

    version = result.version
    assert not result.unchanged
    assert version.version_number == 1
    assert version.is_current
    assert version.mime_type == PDF_MIME
    assert version.size_bytes == len(content)
    assert version.original_filename == "Criteres_admission.pdf"
    assert version.extraction_status == "pending"
    assert version.storage_key == f"documents/{document.id}/v1/{version.checksum_sha256}.pdf"
    assert storage.read(version.storage_key) == content

    events = db.scalars(select(DocumentEvent).where(DocumentEvent.document_id == document.id)).all()
    assert [(e.event_type, e.version_id) for e in events] == [("version_added", version.id)]
    assert events[0].details["version_number"] == 1
    assert events[0].details["previous_version_id"] is None


def test_new_file_becomes_the_only_current_version(db, document, storage):
    first = store_document_file(db, document.id, io.BytesIO(pdf_bytes("v1")), "a.pdf", storage=storage)
    second = store_document_file(db, document.id, io.BytesIO(docx_bytes("v2")), "a.docx", storage=storage)

    assert second.version.version_number == 2
    assert second.version.mime_type == DOCX_MIME
    assert [(v.version_number, v.is_current) for v in _versions(db, document)] == [(1, False), (2, True)]
    # the old file is kept: a document's history is never erased
    assert storage.exists(first.version.storage_key)
    assert storage.exists(second.version.storage_key)
    event = db.scalars(
        select(DocumentEvent).where(DocumentEvent.version_id == second.version.id)
    ).one()
    assert event.details["previous_version_id"] == first.version.id


def test_same_file_again_is_unchanged(db, document, storage):
    content = pdf_bytes("same")
    first = store_document_file(db, document.id, io.BytesIO(content), "a.pdf", storage=storage)
    again = store_document_file(db, document.id, io.BytesIO(content), "renamed.pdf", storage=storage)

    assert again.unchanged
    assert again.version.id == first.version.id
    assert len(_versions(db, document)) == 1
    assert len(storage.objects) == 1


def test_going_back_to_an_older_file_is_a_new_version(db, document, storage):
    store_document_file(db, document.id, io.BytesIO(pdf_bytes("A")), "a.pdf", storage=storage)
    store_document_file(db, document.id, io.BytesIO(pdf_bytes("B")), "b.pdf", storage=storage)
    third = store_document_file(db, document.id, io.BytesIO(pdf_bytes("A")), "a.pdf", storage=storage)

    assert not third.unchanged
    assert third.version.version_number == 3


def test_refused_files_leave_nothing(db, document, storage):
    with pytest.raises(UnsupportedFileType):
        store_document_file(db, document.id, io.BytesIO(b"MZ fake.pdf"), "fake.pdf", storage=storage)
    with pytest.raises(FileTooLarge):
        store_document_file(
            db, document.id, io.BytesIO(pdf_bytes() * 100), "big.pdf", storage=storage, max_bytes=100
        )
    assert _versions(db, document) == []
    assert storage.objects == {}


def test_unknown_document(db, storage):
    with pytest.raises(LookupError):
        store_document_file(db, 999_999_999, io.BytesIO(pdf_bytes()), "a.pdf", storage=storage)
    assert storage.objects == {}


def test_withdrawn_document_refuses_files(db, document, storage):
    from datetime import datetime, timezone

    document.status = "withdrawn"
    document.withdrawn_at = datetime.now(timezone.utc)
    db.commit()
    with pytest.raises(DocumentNotWritable) as error:
        store_document_file(db, document.id, io.BytesIO(pdf_bytes()), "a.pdf", storage=storage)
    assert error.value.status_code == 409
    assert storage.objects == {}


def test_database_error_removes_the_stored_file(db, document, storage):
    # uploaded_by_id points to no user: the insert fails after the file was saved
    with pytest.raises(IntegrityError):
        store_document_file(
            db, document.id, io.BytesIO(pdf_bytes()), "a.pdf", storage=storage, uploaded_by_id=-1
        )
    assert storage.objects == {}
    assert _versions(db, document) == []


class _BrokenStorage(MemoryStorage):
    def save(self, *args, **kwargs):
        raise StorageUnavailable("SeaweedFS is down")


def test_storage_down_writes_nothing(db, document):
    with pytest.raises(StorageUnavailable):
        store_document_file(db, document.id, io.BytesIO(pdf_bytes()), "a.pdf", storage=_BrokenStorage())
    assert _versions(db, document) == []
