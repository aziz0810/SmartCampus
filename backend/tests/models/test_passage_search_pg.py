from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.models.catalog import Formation, Institution
from app.models.documents import Document, DocumentPassage, DocumentVersion
from app.rag.search import search_passages


class FixedEmbeddingProvider:
    def __init__(self, vector: list[float]) -> None:
        self.vector = vector
        self.calls: list[tuple[str, list[str], int, int]] = []

    async def embed(self, *, model, texts, batch_size, expected_dimension):
        self.calls.append((model, list(texts), batch_size, expected_dimension))
        return [self.vector]


def _vector(first: float, second: float = 0.0) -> list[float]:
    return [first, second, *([0.0] * 1022)]


def _institution_and_formation(session, institution_code: str, formation_code: str):
    institution = Institution(
        code=institution_code,
        name=f"Institution {institution_code}",
    )
    session.add(institution)
    session.flush()
    formation = Formation(
        institution_id=institution.id,
        code=formation_code,
        name=f"Formation {formation_code}",
        kind="licence",
        is_demo=True,
        source_note="SA-53 retrieval test",
    )
    session.add(formation)
    session.flush()
    return institution, formation


def _add_document(
    session,
    *,
    institution: Institution,
    formation: Formation,
    label: str,
    category: str,
    vector: list[float],
    status: str = "published",
    model: str = "bge-m3",
    add_old_version: bool = False,
) -> tuple[Document, DocumentVersion, DocumentPassage]:
    now = datetime.now(timezone.utc)
    document = Document(
        institution_id=institution.id,
        formation_id=formation.id,
        title=f"{label} title",
        category=category,
        status=status,
        published_at=now if status in {"published", "withdrawn"} else None,
        withdrawn_at=now if status == "withdrawn" else None,
        is_demo=True,
        source_note="SA-53 retrieval test",
    )
    session.add(document)
    session.flush()

    if add_old_version:
        old_version = DocumentVersion(
            document_id=document.id,
            version_number=1,
            is_current=False,
            storage_key=f"sa53-search/{uuid4().hex}-old.pdf",
            original_filename="old.pdf",
            mime_type="application/pdf",
            size_bytes=100,
            checksum_sha256=hashlib.sha256(f"{label}-old".encode()).hexdigest(),
            extraction_status="ok",
            extracted_at=now,
        )
        session.add(old_version)
        session.flush()
        session.add(
            DocumentPassage(
                version_id=old_version.id,
                chunk_index=0,
                text=f"{label} stale passage",
                content_sha256=hashlib.sha256(f"{label}-stale".encode()).hexdigest(),
                embedding=vector,
                embedding_model=model,
            )
        )
        version_number = 2
    else:
        version_number = 1

    version = DocumentVersion(
        document_id=document.id,
        version_number=version_number,
        is_current=True,
        storage_key=f"sa53-search/{uuid4().hex}.pdf",
        original_filename=f"{label}.pdf",
        mime_type="application/pdf",
        size_bytes=100,
        checksum_sha256=hashlib.sha256(label.encode()).hexdigest(),
        extraction_status="ok",
        extracted_at=now,
    )
    session.add(version)
    session.flush()
    passage = DocumentPassage(
        version_id=version.id,
        chunk_index=0,
        text=f"{label} passage text",
        page_number=7,
        section="Tarifs",
        content_sha256=hashlib.sha256(label.encode()).hexdigest(),
        embedding=vector,
        embedding_model=model,
    )
    session.add(passage)
    session.flush()
    return document, version, passage


def _seed_search_rows(session):
    iit, licence = _institution_and_formation(session, f"SA53I{uuid4().hex[:8]}", "LIC")
    _, prepa = _institution_and_formation(session, f"SA53P{uuid4().hex[:8]}", "PREPA")
    isb, isb_formation = _institution_and_formation(
        session, f"SA53B{uuid4().hex[:8]}", "ISB"
    )
    exact = _add_document(
        session,
        institution=iit,
        formation=licence,
        label="Frais de scolarité Licence",
        category="frais",
        vector=_vector(1.0),
    )
    _add_document(
        session,
        institution=iit,
        formation=prepa,
        label="Programme préparatoire",
        category="programme",
        vector=_vector(0.8, 0.6),
    )
    _add_document(
        session,
        institution=isb,
        formation=isb_formation,
        label="Tarifs ISB",
        category="frais",
        vector=_vector(0.0, 1.0),
    )
    _add_document(
        session,
        institution=iit,
        formation=licence,
        label="Retired fees",
        category="frais",
        vector=_vector(1.0),
        status="withdrawn",
    )
    historical = _add_document(
        session,
        institution=iit,
        formation=licence,
        label="Current fees",
        category="frais",
        vector=_vector(1.0),
        add_old_version=True,
    )
    _add_document(
        session,
        institution=iit,
        formation=licence,
        label="Wrong embedding model",
        category="frais",
        vector=_vector(1.0),
        model="another-model",
    )
    session.flush()
    return iit, licence, prepa, exact, historical


def test_search_ranks_current_published_passages_and_applies_filters(session):
    iit, licence, prepa, exact, historical = _seed_search_rows(session)
    provider = FixedEmbeddingProvider(_vector(1.0))

    results = asyncio.run(
        search_passages(
            session,
            provider,
            "  frais de scolarité  ",
            top_k=10,
            min_score=0.0,
        )
    )

    ids = [item.passage_id for item in results]
    assert exact[2].id in ids
    assert historical[2].id in ids
    assert ids.index(exact[2].id) < ids.index(historical[2].id)
    assert all(item.title != "Retired fees title" for item in results)
    assert all("stale passage" not in item.text for item in results)
    assert all(item.title != "Wrong embedding model title" for item in results)
    assert [item.score for item in results] == sorted(
        (item.score for item in results), reverse=True
    )
    exact_result = next(item for item in results if item.passage_id == exact[2].id)
    assert exact_result.document_id == exact[0].id
    assert exact_result.version_id == exact[1].id
    assert exact_result.title == "Frais de scolarité Licence title"
    assert exact_result.category == "frais"
    assert exact_result.institution == iit.name
    assert exact_result.page_number == 7
    assert exact_result.section == "Tarifs"
    assert exact_result.text == "Frais de scolarité Licence passage text"
    assert exact_result.score == pytest.approx(1.0)
    assert provider.calls == [("bge-m3", ["frais de scolarité"], 1, 1024)]

    by_institution = asyncio.run(
        search_passages(
            session,
            provider,
            "frais de scolarité",
            institution_code=iit.code,
            min_score=-1.0,
        )
    )
    assert all(item.institution == iit.name for item in by_institution)

    by_formation = asyncio.run(
        search_passages(
            session,
            provider,
            "frais de scolarité",
            formation_id=licence.id,
            min_score=-1.0,
        )
    )
    assert all(item.document_id != historical[0].id or item.version_id == historical[1].id for item in by_formation)
    assert all(item.title != "Programme préparatoire title" for item in by_formation)

    by_category = asyncio.run(
        search_passages(
            session,
            provider,
            "frais de scolarité",
            category="frais",
            min_score=-1.0,
        )
    )
    assert all(item.category == "frais" for item in by_category)
    assert all(item.title != "Programme préparatoire title" for item in by_category)

    by_threshold = asyncio.run(
        search_passages(session, provider, "frais de scolarité", min_score=0.75)
    )
    assert all(item.score >= 0.75 for item in by_threshold)
    assert all(item.title != "Tarifs ISB title" for item in by_threshold)


def test_search_returns_empty_for_no_eligible_indexed_passages(session):
    provider = FixedEmbeddingProvider(_vector(1.0))

    results = asyncio.run(
        search_passages(
            session,
            provider,
            "frais de scolarité",
            institution_code=f"SA53-EMPTY-{uuid4().hex[:8]}",
        )
    )

    assert results == []
    assert provider.calls == []
