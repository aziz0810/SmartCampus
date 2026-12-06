from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import StatementError

from app.models.catalog import Institution
from app.models.documents import (
    Document,
    DocumentPassage,
    DocumentSection,
    DocumentVersion,
)
from app.services.document_passages import index_version, remove_document


class FakeEmbeddingProvider:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, list[str], int, int]] = []

    async def embed(
        self,
        *,
        model: str,
        texts: list[str],
        batch_size: int,
        expected_dimension: int,
    ) -> list[list[float]]:
        self.calls.append((model, list(texts), batch_size, expected_dimension))
        if self.fail:
            raise RuntimeError("fake embedding failure")
        return [[float(index)] * expected_dimension for index, _ in enumerate(texts)]


def _published_version(db, *, label: str, version_number: int = 1, text: str = "First section."):
    now = datetime.now(timezone.utc)
    institution = Institution(
        code=f"SA46-{uuid4().hex[:10]}",
        name=f"SA-46 test institution {label}",
    )
    db.add(institution)
    db.flush()
    document = Document(
        institution_id=institution.id,
        title=f"SA-46 test document {label}",
        category="programme",
        status="published",
        published_at=now,
        is_demo=True,
        source_note="SA-46 automated test",
    )
    db.add(document)
    db.flush()
    version = DocumentVersion(
        document_id=document.id,
        version_number=version_number,
        is_current=True,
        storage_key=f"sa46-tests/{uuid4().hex}.pdf",
        original_filename=f"{label}.pdf",
        mime_type="application/pdf",
        size_bytes=100,
        checksum_sha256=hashlib.sha256(label.encode()).hexdigest(),
        extraction_status="ok",
        extracted_at=now,
    )
    db.add(version)
    db.flush()
    db.add(
        DocumentSection(
            version_id=version.id,
            position=1,
            page_number=2,
            heading="Admission",
            heading_level=1,
            text=text,
        )
    )
    db.flush()
    return document, version


def _passages(db, document_id: int) -> list[DocumentPassage]:
    version_ids = select(DocumentVersion.id).where(DocumentVersion.document_id == document_id)
    return list(
        db.scalars(
            select(DocumentPassage)
            .where(DocumentPassage.version_id.in_(version_ids))
            .order_by(DocumentPassage.version_id, DocumentPassage.chunk_index)
        )
    )


def test_reindex_is_idempotent_and_new_version_replaces_old_passages(session):
    document, version_one = _published_version(
        session,
        label="reindex",
        text="Filière | Tarif\nLicence | 1000 TND",
    )
    provider = FakeEmbeddingProvider()

    first_count = asyncio.run(index_version(session, version_one.id, provider))
    first_rows = _passages(session, document.id)
    second_count = asyncio.run(index_version(session, version_one.id, provider))

    assert first_count == second_count == 1
    assert len(_passages(session, document.id)) == 1
    assert first_rows[0].text == "Filière | Tarif\nLicence | 1000 TND"
    assert first_rows[0].section == "Admission"
    assert first_rows[0].page_number == 2
    assert len(first_rows[0].embedding) == 1024
    assert provider.calls[0][1] == ["Filière | Tarif\nLicence | 1000 TND"]

    version_one.is_current = False
    session.flush()
    now = datetime.now(timezone.utc)
    version_two = DocumentVersion(
        document_id=document.id,
        version_number=2,
        is_current=True,
        storage_key=f"sa46-tests/{uuid4().hex}.pdf",
        original_filename="reindex-v2.pdf",
        mime_type="application/pdf",
        size_bytes=100,
        checksum_sha256=hashlib.sha256(b"reindex-v2").hexdigest(),
        extraction_status="ok",
        extracted_at=now,
    )
    session.add(version_two)
    session.flush()
    session.add(
        DocumentSection(
            version_id=version_two.id,
            position=1,
            page_number=1,
            heading="Updated",
            heading_level=1,
            text="Current version content.",
        )
    )
    session.flush()

    assert asyncio.run(index_version(session, version_two.id, provider)) == 1
    [current_passage] = _passages(session, document.id)
    assert current_passage.version_id == version_two.id
    assert current_passage.text == "Current version content."


def test_embedding_failure_keeps_existing_passages(session):
    document, version = _published_version(session, label="failure")
    assert asyncio.run(index_version(session, version.id, FakeEmbeddingProvider())) == 1
    before = [(row.id, row.version_id, row.text) for row in _passages(session, document.id)]

    with pytest.raises(RuntimeError, match="fake embedding failure"):
        asyncio.run(index_version(session, version.id, FakeEmbeddingProvider(fail=True)))

    after = [(row.id, row.version_id, row.text) for row in _passages(session, document.id)]
    assert after == before


def test_remove_document_deletes_passages_for_every_version(session):
    document, old_version = _published_version(session, label="remove-v1")
    old_version.is_current = False
    session.flush()
    now = datetime.now(timezone.utc)
    current_version = DocumentVersion(
        document_id=document.id,
        version_number=2,
        is_current=True,
        storage_key=f"sa46-tests/{uuid4().hex}.pdf",
        original_filename="remove-v2.pdf",
        mime_type="application/pdf",
        size_bytes=100,
        checksum_sha256=hashlib.sha256(b"remove-v2").hexdigest(),
        extraction_status="ok",
        extracted_at=now,
    )
    session.add(current_version)
    session.flush()
    for version in (old_version, current_version):
        session.add(
            DocumentPassage(
                version_id=version.id,
                chunk_index=0,
                text=f"version {version.version_number}",
                content_sha256=hashlib.sha256(str(version.version_number).encode()).hexdigest(),
                embedding=[0.0] * 1024,
                embedding_model="bge-m3",
            )
        )
    session.flush()

    assert remove_document(session, document.id) == 2
    assert _passages(session, document.id) == []
    assert remove_document(session, document.id) == 0


def test_index_requires_published_current_version_with_extracted_text(session):
    document, version = _published_version(session, label="eligibility")
    provider = FakeEmbeddingProvider()

    document.status = "draft"
    with pytest.raises(ValueError, match="published document"):
        asyncio.run(index_version(session, version.id, provider))

    document.status = "published"
    version.extraction_status = "pending"
    with pytest.raises(ValueError, match="usable extracted text"):
        asyncio.run(index_version(session, version.id, provider))

    version.extraction_status = "failed"
    with pytest.raises(ValueError, match="usable extracted text"):
        asyncio.run(index_version(session, version.id, provider))

    version.extraction_status = "ok"
    version.is_current = False
    with pytest.raises(ValueError, match="not the current version"):
        asyncio.run(index_version(session, version.id, provider))

    assert provider.calls == []


def test_embedding_dimension_is_1024_and_rejects_wrong_size(session):
    _, version = _published_version(session, label="vector-dimension")
    stored = DocumentPassage(
        version_id=version.id,
        chunk_index=0,
        text="A valid 1024-dimensional vector.",
        content_sha256=hashlib.sha256(b"valid vector").hexdigest(),
        embedding=[0.25] * 1024,
        embedding_model="bge-m3",
    )
    session.add(stored)
    session.flush()

    vector = session.scalar(
        select(DocumentPassage.embedding).where(DocumentPassage.id == stored.id)
    )
    assert vector is not None
    assert len(vector) == 1024
    assert session.scalar(
        select(func.vector_dims(DocumentPassage.embedding)).where(
            DocumentPassage.id == stored.id
        )
    ) == 1024

    wrong_size = DocumentPassage(
        version_id=version.id,
        chunk_index=1,
        text="Wrong-sized vector.",
        content_sha256=hashlib.sha256(b"wrong vector").hexdigest(),
        embedding=[0.5] * 1023,
        embedding_model="bge-m3",
    )
    session.add(wrong_size)
    with pytest.raises((StatementError, ValueError)):
        session.flush()
