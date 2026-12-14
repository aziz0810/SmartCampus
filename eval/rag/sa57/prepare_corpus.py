"""Fetch the pinned IIT corpus, seed the isolated database, and index it."""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

from eval.rag.sa57.runtime import BACKEND_ROOT, REPO_ROOT, add_backend_to_path, require_disposable_database
from eval.rag.sa57.validation import load_sources

SOURCES_PATH = Path(__file__).with_name("corpus_sources.json")


def _fetch_sources(sources: dict[str, dict]) -> dict[str, tuple[bytes, list]]:
    add_backend_to_path()
    from app.services.text_extraction import extract_pdf
    from scraper.config import ScraperSettings
    from scraper.fetch import PoliteFetcher, sanitize_pdf_text

    fetcher = PoliteFetcher(
        ScraperSettings(),
        cache_dir=REPO_ROOT / "backend" / "scraper" / "output" / "cache",
        min_interval=2.0,
        max_pages=len(sources) + 1,
    )
    downloaded: dict[str, tuple[bytes, list]] = {}
    try:
        fetcher.check_robots()
        for source_id, source in sources.items():
            content = fetcher.fetch_pdf_bytes(SimpleNamespace(url=source["source_url"]))
            digest = hashlib.sha256(content).hexdigest()
            if digest != source["sha256"]:
                raise RuntimeError(
                    f"Pinned source {source_id} changed: expected SHA-256 "
                    f"{source['sha256']}, got {digest}. Review it before updating the manifest."
                )
            result = extract_pdf(content)
            if result.status != "ok" or not result.sections:
                raise RuntimeError(f"Could not fully extract pinned source {source_id}.")
            sections = []
            for section in result.sections:
                text = sanitize_pdf_text(section.text)
                if text.strip():
                    sections.append((section.page_number, section.heading, section.heading_level, text))
            if not sections:
                raise RuntimeError(f"Pinned source {source_id} has no sanitized text to index.")
            downloaded[source_id] = (content, sections)
            print(f"verified {source_id}: {len(sections)} pages, sha256={digest}")
    finally:
        fetcher.close()
    return downloaded


def _migrate_database(env: dict[str, str]) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("Alembic upgrade failed; inspect the local backend migration output.")


def _seed_rows(sources: dict[str, dict], downloaded: dict[str, tuple[bytes, list]]) -> list[int]:
    add_backend_to_path()
    from sqlalchemy import delete, select

    from app.db import SessionLocal
    from app.models.catalog import Institution
    from app.models.documents import Document, DocumentSection, DocumentVersion

    with SessionLocal() as session:
        institution = session.scalar(select(Institution).where(Institution.code == "iit"))
        if institution is None:
            institution = Institution(code="iit", name="IIT Sfax", website_url="https://iit.tn")
            session.add(institution)
            session.flush()

        version_ids: list[int] = []
        for source_id, source in sources.items():
            content, sections = downloaded[source_id]
            marker = f"sa57-corpus:{source_id}"
            document = session.scalar(
                select(Document).where(
                    Document.institution_id == institution.id,
                    Document.source_note.like(f"{marker};%"),
                )
            )
            note = (
                f"{marker}; official source={source['source_url']}; "
                f"sha256={source['sha256']}; fetched={date.today().isoformat()}; "
                "evaluation-only; PDF bytes are not stored; is_demo=false"
            )
            if document is None:
                document = Document(
                    institution_id=institution.id,
                    title=source["title"],
                    category=source["category"],
                    language=source["language"],
                    status="published",
                    published_at=datetime.now(timezone.utc),
                    is_demo=False,
                    source_note=note,
                )
                session.add(document)
                session.flush()
            else:
                document.title = source["title"]
                document.category = source["category"]
                document.language = source["language"]
                document.status = "published"
                document.published_at = document.published_at or datetime.now(timezone.utc)
                document.is_demo = False
                document.source_note = note

            version = session.scalar(
                select(DocumentVersion).where(
                    DocumentVersion.document_id == document.id,
                    DocumentVersion.version_number == 1,
                )
            )
            filename = unquote(Path(urlparse(source["source_url"]).path).name)
            if version is None:
                version = DocumentVersion(
                    document_id=document.id,
                    version_number=1,
                    is_current=True,
                    storage_key=f"sa57-eval/{source_id}/{source['sha256']}.pdf",
                    original_filename=filename,
                    mime_type="application/pdf",
                    size_bytes=len(content),
                    checksum_sha256=source["sha256"],
                    extraction_status="ok",
                    extraction_note="Extracted in memory from a pinned official IIT PDF for SA-57 evaluation.",
                    extracted_at=datetime.now(timezone.utc),
                )
                session.add(version)
                session.flush()
            else:
                session.execute(
                    delete(DocumentSection).where(DocumentSection.version_id == version.id)
                )
                version.is_current = True
                version.storage_key = f"sa57-eval/{source_id}/{source['sha256']}.pdf"
                version.original_filename = filename
                version.size_bytes = len(content)
                version.checksum_sha256 = source["sha256"]
                version.extraction_status = "ok"
                version.extraction_note = "Extracted in memory from a pinned official IIT PDF for SA-57 evaluation."
                version.extracted_at = datetime.now(timezone.utc)

            for position, (page_number, heading, heading_level, text) in enumerate(sections, start=1):
                session.add(
                    DocumentSection(
                        version_id=version.id,
                        position=position,
                        page_number=page_number,
                        heading=heading,
                        heading_level=heading_level,
                        text=text,
                    )
                )
            version_ids.append(version.id)

        session.commit()
    return version_ids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Seed and index the pinned SA-57 IIT corpus in a disposable PostgreSQL database."
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=SOURCES_PATH,
        help="Source manifest (defaults to eval/rag/sa57/corpus_sources.json).",
    )
    args = parser.parse_args(argv)

    add_backend_to_path()
    from app.config import settings

    require_disposable_database(settings)
    sources = load_sources(args.sources)
    fetched = _fetch_sources(sources)
    _migrate_database(dict(os.environ))
    version_ids = _seed_rows(sources, fetched)

    # Use the production CLI path so the disposable corpus is chunked and
    # embedded under the same rules as uploaded documents.
    from app.rag.index_cli import main as index_main

    return index_main([str(version_id) for version_id in version_ids])


if __name__ == "__main__":
    raise SystemExit(main())
