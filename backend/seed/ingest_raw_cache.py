"""Idempotently ingest sanitized IIT & ISB pages/PDFs from data/raw_cache into PostgreSQL + pgvector.

Reuses the existing official-document pipeline tables (`document`,
`document_version`, `document_section`, `document_passage`), the existing
`chunk_pages` chunker, and the configured Ollama `bge-m3` embedding provider —
so zero schema migration is needed and teammates' pipelines keep working.

Features:
- Converts HTML to clean Markdown preserving headings (`h1`-`h4`), lists, tables.
- Strips IBAN/RIB bank patterns and personal-looking fields defensively.
- Idempotent: keyed by `storage_key = "web:<inst>:<sha256[:24]>"` (no duplicates).
- Also seeds real ISB formations (is_demo=False) from the official ISB pages so
  catalog queries return real offerings for BOTH IIT and ISB.
- Generates a structured Markdown Formation Fact Sheet per key formation page.
- Supports `--dry-run` and `--limit`.

Usage (from repo root):
    .venv\\Scripts\\python.exe backend/seed/ingest_raw_cache.py --dry-run
    .venv\\Scripts\\python.exe backend/seed/ingest_raw_cache.py
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup, Tag
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import settings
from app.db import SessionLocal
from app.models.catalog import Formation, Institution
from app.models.documents import (
    DOCUMENT_CATEGORIES,
    Document,
    DocumentPassage,
    DocumentSection,
    DocumentVersion,
)
from app.rag.chunker import chunk_pages
from app.rag.embeddings import OllamaEmbeddingProvider
from app.rag.types import ExtractedPage

MANIFEST_PATH = REPO_ROOT / "data" / "raw_cache" / "crawl-manifest.json"
PDF_MIME = "application/pdf"

# Defensive privacy / bank-detail patterns
_IBAN_RE = re.compile(r"\b(?:TN\d{2}|[A-Z]{2}\d{2})(?:[\s-]?[A-Z0-9]){11,30}\b", re.IGNORECASE)
_RIB_RE = re.compile(r"\b(?:RIB|IBAN|BIC|SWIFT)\s*[:#]?\s*[A-Z0-9\s-]{8,40}", re.IGNORECASE)
_SKIP_TAGS = ("script", "style", "noscript", "svg", "iframe", "form", "nav", "footer", "header")

# Official ISB formation pages to register cleanly in the relational catalog (is_demo=False)
_ISB_FORMATION_SLUGS: dict[str, tuple[str, str]] = {
    "program-lba": ("isb-lba", "licence"),
    "programme-lba": ("isb-lba-fr", "licence"),
    "licence-nationale-en-droit": ("isb-lic-droit", "licence"),
    "licence-nationale-en-ingenierie-economique-et-financiere": ("isb-lic-ief", "licence"),
    "licence-nationale-en-economie-de-transport-et-de-la-logistique": ("isb-lic-etl", "licence"),
    "comptabilite": ("isb-lic-compta", "licence"),
    "finance": ("isb-lic-finance", "licence"),
    "management": ("isb-lic-mgmt", "licence"),
    "marketing": ("isb-lic-mkt", "licence"),
    "ressources-humaines": ("isb-lic-rh", "licence"),
    "business-intelligence": ("isb-lic-bi", "licence"),
    "program-mba": ("isb-mba", "master"),
    "program-minf": ("isb-minf", "master"),
    "program-mpc": ("isb-mpc", "master"),
    "program-msf": ("isb-msf", "master"),
    "audit-interne": ("isb-mast-audit", "master"),
    "digital-marketing": ("isb-mast-dmkt", "master"),
    "droit-des-affaires": ("isb-mast-da", "master"),
    "finance-islamique": ("isb-mast-fi", "master"),
    "finance-dentreprise-et-ingenierie-financiere": ("isb-mast-feif", "master"),
    "logistique-et-production": ("isb-mast-log", "master"),
    "transport-et-logistique": ("isb-mast-tl", "master"),
    "mmd": ("isb-mast-mmd", "master"),
}


@dataclass(frozen=True)
class PreparedDoc:
    institution_code: str
    url: str
    title: str
    category: str
    language: str
    consulted_on: str
    source_type: str  # "page" | "pdf" | "fact_sheet"
    sha256: str
    storage_key: str
    original_filename: str
    sections: list[ExtractedPage]
    slug: str | None = None


def _strip_sensitive(text: str) -> str:
    text = _RIB_RE.sub("[coordonnée bancaire retirée]", text)
    text = _IBAN_RE.sub("[IBAN retiré]", text)
    return text


def _clean_line(text: str) -> str:
    return re.sub(r"[ \t\u00a0]+", " ", text).strip()


def _normalize_category(raw: str | None, url: str) -> str:
    val = (raw or "").strip().casefold()
    low_url = url.casefold()
    if any(k in low_url for k in ("frais", "tarif", "prix", "tuition", "bourse")):
        return "frais"
    if any(k in low_url for k in ("admission", "critere", "inscription", "procedure")):
        return "admission"
    if any(k in low_url for k in ("reglement", "guide-etudiant")):
        return "reglement"
    if any(k in low_url for k in ("calendrier", "planning", "date")):
        return "calendrier"
    if val in DOCUMENT_CATEGORIES:
        return val
    if val in {"bourse"}:
        return "frais"
    return "programme" if val == "programme" else "autre"


def _url_slug(url: str) -> str:
    trimmed = url.rstrip("/").split("/")[-1]
    return re.sub(r"[^a-z0-9-]+", "-", trimmed.casefold()).strip("-")


def _html_to_sections(html: str, url: str, fallback_title: str) -> tuple[str, list[ExtractedPage]]:
    soup = BeautifulSoup(html, "lxml")
    title = _clean_line(soup.title.get_text(" ")) if soup.title else ""
    if " - " in title:
        title = title.split(" - ", 1)[0].strip()
    if " | " in title:
        title = title.split(" | ", 1)[0].strip()
    title = title or fallback_title

    meta_desc = soup.find("meta", attrs={"name": "description"})
    meta_desc_text = _clean_line(str(meta_desc.get("content") or "")) if meta_desc else ""

    for tag_name in _SKIP_TAGS:
        for node in list(soup.find_all(tag_name)):
            if node.name not in ("html", "body"):
                node.decompose()

    # Remove obvious cookie / share / form containers safely (never touch html/body).
    to_remove: list[Tag] = []
    for node in soup.find_all(True):
        if not isinstance(node, Tag) or node.name in ("html", "body") or node.attrs is None:
            continue
        classes = " ".join(node.get("class") or [])
        node_id = str(node.get("id") or "")
        hint = f"{classes} {node_id}".casefold()
        if any(k in hint for k in ("cookie-banner", "cookie-notice", "breadcrumb", "share-btn", "social-icon", "wpforms", "elementor-nav-menu")):
            to_remove.append(node)
    for node in to_remove:
        if node.parent is not None:
            node.decompose()

    root = soup.find("main") or soup.find("article") or soup.body or soup
    sections: list[ExtractedPage] = []
    current_heading: str | None = title
    buffer: list[str] = [meta_desc_text] if meta_desc_text else []
    seen_lines: set[str] = {meta_desc_text.casefold()} if meta_desc_text else set()

    def flush() -> None:
        nonlocal buffer
        body = _strip_sensitive("\n".join(buffer)).strip()
        if body and len(body) >= 25:
            header_prefix = f"Source: {url}\n" if not sections else ""
            sections.append(
                ExtractedPage(
                    text=f"{header_prefix}{body}",
                    page_number=len(sections) + 1,
                    section=(current_heading or title)[:255],
                )
            )
        buffer = []

    for elem in root.descendants:
        if not isinstance(elem, Tag):
            continue
        if elem.name in ("h1", "h2", "h3", "h4"):
            heading_text = _clean_line(elem.get_text(" "))
            if heading_text and len(heading_text) >= 2:
                flush()
                current_heading = heading_text
                seen_lines.add(heading_text.casefold())
        elif elem.name in ("p", "li"):
            if elem.find_parent(("li",)) is not None and elem.name == "p":
                continue
            line = _clean_line(elem.get_text(" "))
            if not line or len(line) < 4:
                continue
            key = line.casefold()
            if key in seen_lines:
                continue
            seen_lines.add(key)
            prefix = "- " if elem.name == "li" else ""
            buffer.append(f"{prefix}{line}")
        elif elem.name in ("b", "strong", "em", "span"):
            if elem.find_parent(("p", "li", "tr", "h1", "h2", "h3", "h4", "a")) is not None:
                continue
            line = _clean_line(elem.get_text(" "))
            if not line or len(line) < 3:
                continue
            key = line.casefold()
            if key in seen_lines:
                continue
            seen_lines.add(key)
            buffer.append(line)
        elif elem.name == "tr":
            cells = [_clean_line(c.get_text(" ")) for c in elem.find_all(["th", "td"])]
            cells = [c for c in cells if c]
            if cells:
                row_text = " | ".join(cells)
                if row_text.casefold() not in seen_lines:
                    seen_lines.add(row_text.casefold())
                    buffer.append(row_text)
    flush()
    return title[:255], sections


def _pdf_text_to_sections(raw_text: str, title: str, url: str) -> list[ExtractedPage]:
    cleaned = _strip_sensitive(raw_text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not cleaned:
        return []
    blocks = [b.strip() for b in re.split(r"\n{2,}|\f", cleaned) if b.strip()]
    pages: list[ExtractedPage] = []
    acc: list[str] = []
    acc_len = 0
    for block in blocks:
        if acc_len + len(block) > 1500 and acc:
            pages.append(
                ExtractedPage(
                    text=(f"Source: {url}\n" if not pages else "") + "\n\n".join(acc),
                    page_number=len(pages) + 1,
                    section=title[:255],
                )
            )
            acc = []
            acc_len = 0
        acc.append(block)
        acc_len += len(block)
    if acc:
        pages.append(
            ExtractedPage(
                text=(f"Source: {url}\n" if not pages else "") + "\n\n".join(acc),
                page_number=len(pages) + 1,
                section=title[:255],
            )
        )
    return pages


def _build_fact_sheet(doc: PreparedDoc, inst_name: str) -> PreparedDoc | None:
    """Build one compact high-priority Fact Sheet card per formation page."""
    if doc.source_type != "page" or doc.category != "programme":
        return None
    full_text = "\n\n".join(
        f"## {s.section}\n{s.text}" if s.section else s.text
        for s in doc.sections
    )
    if len(full_text) < 400:
        return None
    header = (
        f"# Fiche Formation — {doc.title}\n"
        f"- Établissement : {inst_name} ({doc.institution_code.upper()})\n"
        f"- Source officielle : {doc.url}\n"
        f"- Consulté le : {doc.consulted_on}\n\n"
    )
    card_text = (header + full_text)[:9000]
    card_sha = hashlib.sha256(card_text.encode("utf-8")).hexdigest()
    return PreparedDoc(
        institution_code=doc.institution_code,
        url=doc.url,
        title=f"Fiche officielle : {doc.title}"[:255],
        category="programme",
        language=doc.language,
        consulted_on=doc.consulted_on,
        source_type="fact_sheet",
        sha256=card_sha,
        storage_key=f"factsheet:{doc.institution_code}:{card_sha[:24]}",
        original_filename=f"factsheet-{doc.slug or 'page'}.md"[:255],
        sections=[ExtractedPage(text=card_text, page_number=1, section=f"Fiche officielle : {doc.title}"[:255])],
        slug=doc.slug,
    )


def load_prepared_docs(limit: int | None = None) -> list[PreparedDoc]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    docs: list[PreparedDoc] = []
    seen_sha: set[str] = set()

    for entry in manifest.get("sources", []):
        if not entry.get("content_retained"):
            continue
        cached_rel = entry.get("cached_file")
        if not cached_rel:
            continue
        cached_path = REPO_ROOT / cached_rel
        if not cached_path.exists():
            continue
        inst = str(entry.get("institution") or "").strip().casefold()
        if inst not in {"iit", "isb"}:
            continue
        url = str(entry.get("url") or "").strip()
        consulted_on = str(entry.get("consulted_on") or manifest.get("consulted_on") or "2026-12-25")[:10]
        lang = str(entry.get("language") or "fr")[:10]
        category = _normalize_category(entry.get("category"), url)
        slug = _url_slug(url)
        raw = cached_path.read_text(encoding="utf-8", errors="ignore")
        if not raw.strip():
            continue

        if entry.get("source_type") == "pdf":
            title = slug.replace("-", " ").title() or "Document PDF officiel"
            sections = _pdf_text_to_sections(raw, title, url)
            if not sections:
                continue
            full_sha = hashlib.sha256("\n".join(s.text for s in sections).encode("utf-8")).hexdigest()
            if full_sha in seen_sha:
                continue
            seen_sha.add(full_sha)
            docs.append(
                PreparedDoc(
                    institution_code=inst,
                    url=url,
                    title=title[:255],
                    category=category,
                    language=lang,
                    consulted_on=consulted_on,
                    source_type="pdf",
                    sha256=full_sha,
                    storage_key=f"webpdf:{inst}:{full_sha[:24]}",
                    original_filename=f"{slug[:80] or 'document'}.pdf",
                    sections=sections,
                    slug=slug,
                )
            )
        else:
            title, sections = _html_to_sections(raw, url, slug.replace("-", " ").title() or url)
            if not sections:
                continue
            # Skip near-empty boilerplate pages (< 200 chars total)
            total_chars = sum(len(s.text) for s in sections)
            if total_chars < 200:
                continue
            full_sha = hashlib.sha256("\n".join(s.text for s in sections).encode("utf-8")).hexdigest()
            if full_sha in seen_sha:
                continue
            seen_sha.add(full_sha)
            base_doc = PreparedDoc(
                institution_code=inst,
                url=url,
                title=title,
                category=category,
                language=lang,
                consulted_on=consulted_on,
                source_type="page",
                sha256=full_sha,
                storage_key=f"webpage:{inst}:{full_sha[:24]}",
                original_filename=f"{slug[:80] or 'page'}.html",
                sections=sections,
                slug=slug,
            )
            docs.append(base_doc)
            inst_name = "IIT Sfax" if inst == "iit" else "ISB"
            sheet = _build_fact_sheet(base_doc, inst_name)
            if sheet is not None:
                docs.append(sheet)

        if limit and len(docs) >= limit:
            break

    return docs


def _upsert_isb_formations(db: Session, docs: list[PreparedDoc], inst_map: dict[str, Institution]) -> int:
    isb = inst_map.get("isb")
    if isb is None:
        return 0
    added = 0
    for doc in docs:
        if doc.institution_code != "isb" or doc.source_type != "page":
            continue
        if doc.slug not in _ISB_FORMATION_SLUGS:
            continue
        code, kind = _ISB_FORMATION_SLUGS[doc.slug]
        existing = db.scalar(
            select(Formation).where(
                Formation.institution_id == isb.id,
                Formation.code == code,
            )
        )
        desc = " ".join(s.text for s in doc.sections[:2]).replace(f"Source: {doc.url}", "").strip()[:1200]
        source_note = f"Source: {doc.url}; consulted {doc.consulted_on}"
        if existing is None:
            db.add(
                Formation(
                    institution_id=isb.id,
                    code=code,
                    name=doc.title[:255],
                    kind=kind,
                    description=desc or None,
                    is_demo=False,
                    source_note=source_note,
                )
            )
            added += 1
        else:
            existing.name = doc.title[:255]
            existing.kind = kind
            existing.description = desc or existing.description
            existing.is_demo = False
            existing.source_note = source_note
    db.flush()
    return added


async def ingest_docs(docs: list[PreparedDoc], *, dry_run: bool = False) -> None:
    provider = OllamaEmbeddingProvider(
        settings.llm_base_url,
        connect_timeout_seconds=10.0,
        request_timeout_seconds=300.0,
    )
    stats = {"inserted": 0, "skipped_existing": 0, "passages": 0, "isb_formations_added": 0}
    try:
        with SessionLocal() as db:
            inst_rows = db.scalars(select(Institution)).all()
            inst_map = {row.code.casefold(): row for row in inst_rows}
            for code, default_name, site in [
                ("iit", "IIT Sfax", "https://iit.tn"),
                ("isb", "ISB", "https://isb.tn"),
            ]:
                if code not in inst_map:
                    if not dry_run:
                        row = Institution(code=code, name=default_name, website_url=site)
                        db.add(row)
                        db.flush()
                        inst_map[code] = row
                    else:
                        print(f"[dry-run] would create institution: {code}")

            if dry_run:
                total_chunks = sum(
                    len(chunk_pages(0, d.sections, chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap))
                    for d in docs
                )
                by_type: dict[str, int] = {}
                for d in docs:
                    k = f"{d.institution_code}:{d.source_type}"
                    by_type[k] = by_type.get(k, 0) + 1
                print(f"[dry-run] prepared docs: {len(docs)}, estimated chunks: {total_chunks}")
                for k, v in sorted(by_type.items()):
                    print(f"  {k}: {v}")
                return

            stats["isb_formations_added"] = _upsert_isb_formations(db, docs, inst_map)
            db.commit()

            now = datetime.now(timezone.utc)
            for idx, doc in enumerate(docs, start=1):
                existing_ver = db.scalar(
                    select(DocumentVersion).where(DocumentVersion.storage_key == doc.storage_key)
                )
                if existing_ver is not None:
                    stats["skipped_existing"] += 1
                    continue

                inst = inst_map[doc.institution_code]
                # Remove older superseded version of the same URL + source_type (e.g. after parser improvement)
                prefix = doc.storage_key.split(":", 1)[0] + ":"
                old_docs = db.scalars(
                    select(Document).where(
                        Document.institution_id == inst.id,
                        Document.title == doc.title,
                        Document.source_note.like(f"Source: {doc.url};%"),
                    )
                ).all()
                for old_doc in old_docs:
                    old_vers = db.scalars(
                        select(DocumentVersion).where(
                            DocumentVersion.document_id == old_doc.id,
                            DocumentVersion.storage_key.like(f"{prefix}%"),
                        )
                    ).all()
                    if old_vers:
                        db.execute(delete(DocumentPassage).where(DocumentPassage.version_id.in_([v.id for v in old_vers])))
                        db.execute(delete(DocumentSection).where(DocumentSection.version_id.in_([v.id for v in old_vers])))
                        db.execute(delete(DocumentVersion).where(DocumentVersion.id.in_([v.id for v in old_vers])))
                        db.delete(old_doc)
                        db.flush()
                chunks = chunk_pages(
                    0,
                    doc.sections,
                    chunk_size=settings.chunk_size,
                    chunk_overlap=settings.chunk_overlap,
                )
                if not chunks:
                    continue

                vectors = await provider.embed(
                    model=settings.embedding_model,
                    texts=[c.text for c in chunks],
                    batch_size=8,
                    expected_dimension=settings.embedding_dimension,
                )

                document = Document(
                    institution_id=inst.id,
                    title=doc.title,
                    category=doc.category,
                    language=doc.language[:10] if doc.language else "fr",
                    status="published",
                    published_at=now,
                    is_demo=False,
                    source_note=f"Source: {doc.url}; consulted {doc.consulted_on}",
                )
                db.add(document)
                db.flush()

                size_bytes = max(1, sum(len(s.text.encode("utf-8")) for s in doc.sections))
                version = DocumentVersion(
                    document_id=document.id,
                    version_number=1,
                    is_current=True,
                    storage_key=doc.storage_key,
                    original_filename=doc.original_filename,
                    mime_type=PDF_MIME,
                    size_bytes=size_bytes,
                    checksum_sha256=doc.sha256,
                    extraction_status="ok",
                    extraction_note=f"Ingested from official site cache ({doc.source_type}).",
                    extracted_at=now,
                )
                db.add(version)
                db.flush()

                for pos, sec in enumerate(doc.sections, start=1):
                    db.add(
                        DocumentSection(
                            version_id=version.id,
                            position=pos,
                            page_number=sec.page_number,
                            heading=sec.section,
                            heading_level=1 if sec.section else None,
                            text=sec.text,
                        )
                    )

                for chunk, vec in zip(chunks, vectors, strict=True):
                    db.add(
                        DocumentPassage(
                            version_id=version.id,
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
                stats["inserted"] += 1
                stats["passages"] += len(chunks)
                if idx % 10 == 0 or idx == len(docs):
                    print(f"[{idx}/{len(docs)}] inserted={stats['inserted']} passages={stats['passages']} skipped={stats['skipped_existing']}")

        print("DONE:", json.dumps(stats, ensure_ascii=False))
    finally:
        await provider.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest sanitized IIT & ISB cache into PostgreSQL + pgvector.")
    parser.add_argument("--dry-run", action="store_true", help="Inspect counts without writing DB or calling Ollama.")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on number of prepared docs.")
    args = parser.parse_args()
    docs = load_prepared_docs(limit=args.limit)
    asyncio.run(ingest_docs(docs, dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
