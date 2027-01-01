"""Clean polluted catalog rows, extract real IIT/ISB specialties & prerequisites, and sync relational DB -> pgvector.

Usage (from repo root):
    .venv\\Scripts\\python.exe backend/seed/sync_catalog_and_rag.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from bs4 import BeautifulSoup
from sqlalchemy import delete, func, select

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import settings
from app.db import SessionLocal
from app.models.catalog import (
    Formation,
    FormationPrerequisite,
    Institution,
    Specialty,
    Subject,
    TuitionFee,
)
from app.models.documents import Document, DocumentPassage, DocumentSection, DocumentVersion
from app.rag.chunker import chunk_pages
from app.rag.embeddings import OllamaEmbeddingProvider
from app.rag.types import ExtractedPage

MANIFEST_PATH = REPO_ROOT / "data" / "raw_cache" / "crawl-manifest.json"
PDF_MIME = "application/pdf"
NAT_RE = re.compile(r"Frais\s+national\s*[:\-]?\s*(\d+(?:[.,]\d+)?)\s*(DT|TND)\s*/\s*(\d+\s*mois)?", re.IGNORECASE)
INT_RE = re.compile(r"Frais\s+international\s*[:\-]?\s*(\d+(?:[.,]\d+)?)\s*(€|EUR)\s*/\s*(\d+\s*mois)?", re.IGNORECASE)
PREREQ_RE = re.compile(r"Pré-?requis\s+(.*?)\s*(?:Frais\s+national|Langue\s+de\s+formation|Contact)", re.IGNORECASE)

IIT_URL_TO_CODE = {
    "https://iit.tn/architecture-2/": ("architecture", "architecture", "École d'Architecture Privée à Sfax"),
    "https://iit.tn/big-data-et-analyse-de-donnees/": ("lic-big-data", "licence", "Licence Big Data à Sfax"),
    "https://iit.tn/filieres-ingenieur/genie-civil/": ("ing-genie-civil", "ingenieur", "Cycle Ingénieur Génie Civil à Sfax"),
    "https://iit.tn/filieres-ingenieur/genie-industriel-2/": ("ing-genie-industriel", "ingenieur", "Cycle Ingénieur Génie Industriel à Sfax"),
    "https://iit.tn/filieres-ingenieur/genie-informatique-2/": ("ing-info", "ingenieur", "Cycle Ingénieur Génie Informatique à Sfax"),
    "https://iit.tn/filieres-ingenieur/genie-mecanique-2/": ("ing-genie-mecanique", "ingenieur", "Cycle Ingénieur Génie Mécanique à Sfax"),
    "https://iit.tn/genie-des-procedes/": ("ing-genie-procedes", "ingenieur", "Ingénieur Génie des Procédés à Sfax"),
    "https://iit.tn/genie-logiciel-systemes-intelligents/": ("lic-info", "licence", "Licence Génie Logiciel à Sfax"),
    "https://iit.tn/licence-en-mecatronique-systemes-intelligents/": ("lic-mecatronique", "licence", "Licence Mécatronique à Sfax"),
    "https://iit.tn/licence-en-systemes-electriques-intelligents-energies-renouvelables/": ("lic-sys-elec", "licence", "Licence Énergies Renouvelables à Sfax"),
    "https://iit.tn/mastere/": ("mastere", "master", "Mastère Industrie 4.0 à Sfax"),
    "https://iit.tn/prepa/": ("prepa", "prepa", "Cycle Préparatoire Ingénieur à Sfax"),
    "https://iit.tn/reseaux-et-cybersecurite/": ("res-cyber", "licence", "Licence Cybersécurité à Sfax"),
    "https://iit.tn/systemes-embarques-internet-des-objets-iot/": ("lic-iot", "licence", "Licence Systèmes Embarqués à Sfax"),
}

ISB_FIXES: dict[str, tuple[str | None, str | None]] = {
    "isb-mast-da": ("licence", "Licence Droit des Affaires en Tunisie"),
    "isb-mast-log": ("licence", "Licence Logistique et Production en Tunisie"),
    "isb-mast-tl": ("licence", "Licence Transport et Logistique en Tunisie"),
    "isb-lic-ief": ("licence", "Licence Nationale en Ingénierie Économique et Financière"),
    "isb-mast-fi": ("master", "Mastère Finance Islamique en Tunisie"),
}

ING_INFO_SPECIALTIES = (
    ("glid", "GLID – Génie Logiciel et Informatique Décisionnelle"),
    ("arsi", "ARSI – Administration Réseau et Sécurité Informatique"),
    ("sdia", "SDIA – Science des Données et Intelligence Artificielle"),
)


def _clean_catalog_and_extract() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    by_url = {s["url"]: s for s in manifest["sources"] if s.get("content_retained")}

    with SessionLocal() as db:
        # 1. Remove polluted career-sector subjects and 'general' placeholder specialties
        del_subj = db.execute(delete(Subject)).rowcount
        del_spec = db.execute(
            delete(Specialty).where(func.lower(Specialty.code) == "general")
        ).rowcount

        # Remove duplicate ISB formation if present
        dup_lba = db.scalar(select(Formation).where(Formation.code == "isb-lba-fr"))
        if dup_lba is not None:
            db.delete(dup_lba)
            db.flush()

        # Fix ISB kinds and titles
        for code, (new_kind, new_name) in ISB_FIXES.items():
            row = db.scalar(select(Formation).where(Formation.code == code))
            if row is not None:
                if new_kind:
                    row.kind = new_kind
                if new_name:
                    row.name = new_name

        # Ensure IIT mastere exists + real fees & prerequisites from raw_cache
        iit = db.scalar(select(Institution).where(Institution.code == "iit"))
        assert iit is not None
        prereq_added = 0
        fees_added = 0

        for url, (fcode, kind, name) in IIT_URL_TO_CODE.items():
            entry = by_url.get(url)
            if not entry:
                continue
            raw = (REPO_ROOT / entry["cached_file"]).read_text(encoding="utf-8", errors="ignore")
            txt = " ".join(BeautifulSoup(raw, "lxml").get_text(" ").split())
            consulted = entry.get("consulted_on", "2026-12-25")
            source_note = f"Source: {url}; consulted {consulted}"

            formation = db.scalar(
                select(Formation).where(Formation.institution_id == iit.id, Formation.code == fcode)
            )
            if formation is None:
                formation = Formation(
                    institution_id=iit.id,
                    code=fcode,
                    name=name,
                    kind=kind,
                    description=txt[:600],
                    is_demo=False,
                    source_note=source_note,
                )
                db.add(formation)
                db.flush()
            else:
                formation.source_note = source_note
                formation.is_demo = False

            # Tuition fees (national & international)
            for regex, fee_type, currency in (
                (NAT_RE, "national_9_mois", "TND"),
                (INT_RE, "international_9_mois", "EUR"),
            ):
                m = regex.search(txt)
                if not m:
                    continue
                amount = Decimal(m.group(1).replace(",", "."))
                existing_fee = db.scalar(
                    select(TuitionFee).where(
                        TuitionFee.formation_id == formation.id,
                        TuitionFee.academic_year == "2026-2027",
                        TuitionFee.fee_type == fee_type,
                    )
                )
                if existing_fee is None:
                    db.add(
                        TuitionFee(
                            formation_id=formation.id,
                            academic_year="2026-2027",
                            fee_type=fee_type,
                            amount=amount,
                            currency=currency,
                            is_demo=False,
                            source_note=f"{source_note}; tarif par 9 mois",
                        )
                    )
                    fees_added += 1

            # Prerequisites
            pm = PREREQ_RE.search(txt)
            if pm:
                prereq_desc = pm.group(1).strip(" :|-")
                if prereq_desc:
                    existing_pre = db.scalar(
                        select(FormationPrerequisite).where(
                            FormationPrerequisite.formation_id == formation.id
                        )
                    )
                    if existing_pre is None:
                        db.add(
                            FormationPrerequisite(
                                formation_id=formation.id,
                                description=prereq_desc[:400],
                                is_demo=False,
                                source_note=source_note,
                            )
                        )
                        prereq_added += 1

            # Real specialties for Génie Informatique (GLID, ARSI, SDIA)
            if fcode == "ing-info":
                for scode, sname in ING_INFO_SPECIALTIES:
                    if sname.split(" – ")[0] in txt:
                        existing_sp = db.scalar(
                            select(Specialty).where(
                                Specialty.formation_id == formation.id,
                                Specialty.code == scode,
                            )
                        )
                        if existing_sp is None:
                            db.add(
                                Specialty(
                                    formation_id=formation.id,
                                    code=scode,
                                    name=sname,
                                    is_demo=False,
                                    source_note=source_note,
                                )
                            )

        db.commit()
        print(
            f"Cleaned subjects={del_subj}, placeholder_specialties={del_spec}; "
            f"added fees={fees_added}, prerequisites={prereq_added}."
        )


async def _sync_catalog_to_rag() -> None:
    provider = OllamaEmbeddingProvider(
        settings.llm_base_url,
        connect_timeout_seconds=10.0,
        request_timeout_seconds=300.0,
    )
    synced = 0
    skipped = 0
    passages_total = 0
    now = datetime.now(timezone.utc)
    try:
        with SessionLocal() as db:
            rows = db.execute(
                select(Formation, Institution)
                .join(Institution, Institution.id == Formation.institution_id)
                .where(Formation.is_demo.is_(False))
                .order_by(Institution.code, Formation.code)
            ).all()

            for formation, institution in rows:
                specialties = db.scalars(
                    select(Specialty).where(Specialty.formation_id == formation.id).order_by(Specialty.name)
                ).all()
                fees = db.scalars(
                    select(TuitionFee)
                    .where(TuitionFee.formation_id == formation.id, TuitionFee.is_demo.is_(False))
                    .order_by(TuitionFee.academic_year.desc(), TuitionFee.fee_type)
                ).all()
                prereqs = db.scalars(
                    select(FormationPrerequisite).where(
                        FormationPrerequisite.formation_id == formation.id,
                        FormationPrerequisite.is_demo.is_(False),
                    )
                ).all()

                lines = [
                    f"# {formation.name} ({institution.name})",
                    f"- Établissement : {institution.name} ({institution.code.upper()})",
                    f"- Type : {formation.kind}",
                ]
                if formation.source_note:
                    lines.append(f"- {formation.source_note}")
                if formation.description:
                    lines.append(f"\n## Présentation\n{formation.description}")
                if specialties:
                    lines.append("\n## Parcours et spécialités\n" + "\n".join(f"- {s.name}" for s in specialties))
                if prereqs:
                    lines.append("\n## Pré-requis et admission\n" + "\n".join(f"- {p.description}" for p in prereqs))
                if fees:
                    fee_lines = []
                    for fee in fees:
                        period = " / 9 mois" if "9_mois" in fee.fee_type else ""
                        label = "Frais national" if "national" in fee.fee_type else (
                            "Frais international" if "international" in fee.fee_type else fee.fee_type
                        )
                        fee_lines.append(f"- {label} ({fee.academic_year}) : {fee.amount} {fee.currency}{period}")
                    lines.append("\n## Frais de scolarité officiels\n" + "\n".join(fee_lines))

                card = "\n".join(lines)
                sha = hashlib.sha256(card.encode("utf-8")).hexdigest()
                storage_key = f"catalog:{institution.code.casefold()}:{formation.code}:{sha[:16]}"

                existing = db.scalar(
                    select(DocumentVersion).where(DocumentVersion.storage_key == storage_key)
                )
                if existing is not None:
                    skipped += 1
                    continue

                # Remove any previous catalog snapshot for this formation
                old_prefix = f"catalog:{institution.code.casefold()}:{formation.code}:"
                old_vers = db.scalars(
                    select(DocumentVersion).where(DocumentVersion.storage_key.like(f"{old_prefix}%"))
                ).all()
                for ov in old_vers:
                    old_doc = db.get(Document, ov.document_id)
                    db.execute(delete(DocumentPassage).where(DocumentPassage.version_id == ov.id))
                    db.execute(delete(DocumentSection).where(DocumentSection.version_id == ov.id))
                    db.delete(ov)
                    if old_doc is not None:
                        db.delete(old_doc)
                db.flush()

                pages = [ExtractedPage(text=card, page_number=1, section=formation.name[:255])]
                chunks = chunk_pages(
                    0, pages, chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap
                )
                vectors = await provider.embed(
                    model=settings.embedding_model,
                    texts=[c.text for c in chunks],
                    batch_size=8,
                    expected_dimension=settings.embedding_dimension,
                )

                doc = Document(
                    institution_id=institution.id,
                    formation_id=formation.id,
                    title=f"Catalogue officiel : {formation.name}"[:255],
                    category="programme",
                    language="fr",
                    status="published",
                    published_at=now,
                    is_demo=False,
                    source_note=formation.source_note,
                )
                db.add(doc)
                db.flush()

                ver = DocumentVersion(
                    document_id=doc.id,
                    version_number=1,
                    is_current=True,
                    storage_key=storage_key,
                    original_filename=f"catalog-{formation.code}.md"[:255],
                    mime_type=PDF_MIME,
                    size_bytes=len(card.encode("utf-8")),
                    checksum_sha256=sha,
                    extraction_status="ok",
                    extraction_note="Synchronized from relational catalog.",
                    extracted_at=now,
                )
                db.add(ver)
                db.flush()

                db.add(
                    DocumentSection(
                        version_id=ver.id,
                        position=1,
                        page_number=1,
                        heading=formation.name[:255],
                        heading_level=1,
                        text=card,
                    )
                )
                for chunk, vec in zip(chunks, vectors, strict=True):
                    db.add(
                        DocumentPassage(
                            version_id=ver.id,
                            chunk_index=chunk.chunk_index,
                            text=chunk.text,
                            page_number=chunk.page_number,
                            section=chunk.section,
                            content_sha256=chunk.content_sha256,
                            embedding=list(vec),
                            embedding_model=settings.embedding_model,
                        )
                    )
                db.commit()
                synced += 1
                passages_total += len(chunks)

        print(f"DB -> RAG sync complete: synced={synced}, skipped={skipped}, passages={passages_total}")
    finally:
        await provider.close()


if __name__ == "__main__":
    _clean_catalog_and_extract()
    asyncio.run(_sync_catalog_to_rag())
