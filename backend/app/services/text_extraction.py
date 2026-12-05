"""SA-44: extract the text of official documents (PDF, DOCX).

For one ``document_version``: read its file from the storage (SA-42), get the
text in reading order, keep titles and sections when the file has them, save
the result in ``document_section`` and set ``extraction_status``:

- ``ok``: text found everywhere;
- ``partial``: some pages without text (probably scanned images) or unreadable;
- ``failed``: corrupt or password-protected file, no text at all, file missing.

``extraction_note`` says why, in French, for the responsable. There is no OCR:
scanned pages are only reported. Running it again replaces the previous
sections, so retries (SA-49) never duplicate text.

PDF: one section per page (the page number is kept for citations, doc 3:
``{document_id, page}``); a page where a bookmark starts gets that bookmark as
its heading. DOCX: a new section starts at each Word heading style
("Heading 1", "Titre 2", ...); tables are read row by row.

Command line, from ``backend/``::

    python -m app.services.text_extraction <version_id> [<version_id> ...]
"""

from __future__ import annotations

import io
import re
import sys
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.documents import DocumentSection, DocumentVersion
from app.services.document_files import DOCX_MIME, PDF_MIME
from app.storage import FileStorage, StoredObjectNotFound, get_storage

MAX_PDF_PAGES = 1000
MAX_DOCX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # guard against zip bombs
MAX_LISTED_PAGES = 20
MAX_HEADING_LEVEL = 9

_HEADING_STYLE = re.compile(r"^(?:heading|titre)\s*([1-9])$", re.IGNORECASE)
_TITLE_STYLES = {"title", "titre"}
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True)
class Section:
    text: str
    page_number: int | None = None
    heading: str | None = None
    heading_level: int | None = None


@dataclass
class ExtractionResult:
    status: str  # ok | partial | failed
    sections: list[Section] = field(default_factory=list)
    note: str | None = None


# --- cleaning -----------------------------------------------------------------------


def clean_text(text: str) -> str:
    """Normalise extracted text without changing its meaning."""
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = _CONTROL_CHARS.sub("", text)  # PostgreSQL refuses \x00 in text
    # a word cut at the end of a line: "inscrip-\ntion" -> "inscription"
    text = re.sub(r"(\w)-\n[ \t]*([a-zà-öø-ÿ])", r"\1\2", text)
    text = re.sub(r"[ \t ]+", " ", text)
    lines = [line.strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _clean_heading(text: str) -> str | None:
    heading = re.sub(r"\s+", " ", clean_text(text))
    return heading or None


def _page_list(pages: list[int]) -> str:
    shown = ", ".join(str(p) for p in pages[:MAX_LISTED_PAGES])
    return shown + (" ..." if len(pages) > MAX_LISTED_PAGES else "")


# --- PDF ----------------------------------------------------------------------------


def _pdf_bookmarks(reader) -> dict[int, tuple[str, int]]:
    """Page index -> (heading, level) for the bookmarks that start on a page."""
    starts: dict[int, list[tuple[str, int]]] = {}

    def walk(items, level: int) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            try:
                page_index = reader.get_destination_page_number(item)
            except Exception:
                continue
            title = _clean_heading(str(getattr(item, "title", "") or ""))
            if title and page_index is not None and page_index >= 0:
                starts.setdefault(page_index, []).append((title, min(level, MAX_HEADING_LEVEL)))

    try:
        walk(reader.outline, 1)
    except Exception:
        return {}
    return {
        page: (" ; ".join(title for title, _ in items), min(level for _, level in items))
        for page, items in starts.items()
    }


def extract_pdf(data: bytes) -> ExtractionResult:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            # Many PDFs only restrict printing/copying: they open with an empty password.
            try:
                opened = reader.decrypt("")
            except Exception:
                opened = 0
            if not opened:
                return ExtractionResult("failed", note="PDF protégé par mot de passe.")
        page_count = len(reader.pages)
    except Exception as exc:
        return ExtractionResult("failed", note=f"Fichier PDF illisible ({type(exc).__name__}).")
    if page_count == 0:
        return ExtractionResult("failed", note="Le PDF ne contient aucune page.")

    bookmarks = _pdf_bookmarks(reader)
    sections: list[Section] = []
    empty_pages: list[int] = []
    error_pages: list[int] = []
    for index in range(min(page_count, MAX_PDF_PAGES)):
        try:
            text = clean_text(reader.pages[index].extract_text() or "")
        except Exception:
            error_pages.append(index + 1)
            continue
        if not text:
            empty_pages.append(index + 1)
            continue
        heading, level = bookmarks.get(index, (None, None))
        sections.append(Section(text=text, page_number=index + 1, heading=heading, heading_level=level))

    notes = []
    if empty_pages:
        notes.append(f"Pages sans texte : {_page_list(empty_pages)} (document scanné ?).")
    if error_pages:
        notes.append(f"Pages illisibles : {_page_list(error_pages)}.")
    if page_count > MAX_PDF_PAGES:
        notes.append(f"Seules les {MAX_PDF_PAGES} premières pages sur {page_count} ont été lues.")
    if not sections:
        return ExtractionResult(
            "failed", note=" ".join(notes) or "Aucun texte trouvé (document scanné ?)."
        )
    return ExtractionResult("partial" if notes else "ok", sections, " ".join(notes) or None)


# --- DOCX ---------------------------------------------------------------------------


def _heading_level(paragraph) -> int | None:
    style = getattr(paragraph, "style", None)
    name = (getattr(style, "name", None) or "").strip()
    if name.casefold() in _TITLE_STYLES:
        return 1
    match = _HEADING_STYLE.match(name)
    return int(match.group(1)) if match else None


def _table_text(table) -> str:
    rows = []
    for row in table.rows:
        cells: list[str] = []
        for cell in row.cells:
            value = re.sub(r"\s+", " ", clean_text(cell.text))
            if value and (not cells or cells[-1] != value):  # merged cells repeat
                cells.append(value)
        if cells:
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def extract_docx(data: bytes) -> ExtractionResult:
    from docx import Document as WordDocument
    from docx.table import Table

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(info.file_size for info in archive.infolist()) > MAX_DOCX_UNCOMPRESSED_BYTES:
                return ExtractionResult("failed", note="Fichier DOCX trop volumineux une fois décompressé.")
        document = WordDocument(io.BytesIO(data))
        blocks = list(document.iter_inner_content())
    except Exception as exc:
        return ExtractionResult("failed", note=f"Fichier DOCX illisible ({type(exc).__name__}).")

    sections: list[Section] = []
    heading: str | None = None
    level: int | None = None
    parts: list[str] = []

    def close() -> None:
        text = clean_text("\n".join(parts))
        if text or heading:
            sections.append(Section(text=text, heading=heading, heading_level=level))

    for block in blocks:
        if isinstance(block, Table):
            parts.append(_table_text(block))
            continue
        block_level = _heading_level(block)
        title = _clean_heading(block.text) if block_level else None
        if title:
            close()
            heading, level, parts = title, block_level, []
        else:
            parts.append(block.text)
    close()

    if not any(section.text for section in sections):
        return ExtractionResult("failed", note="Aucun texte trouvé dans le document.")
    return ExtractionResult("ok", sections)


def extract_bytes(data: bytes, mime_type: str) -> ExtractionResult:
    try:
        if mime_type == PDF_MIME:
            return extract_pdf(data)
        if mime_type == DOCX_MIME:
            return extract_docx(data)
    except Exception as exc:  # a parser bug must not stop the other documents
        return ExtractionResult("failed", note=f"Erreur inattendue pendant l'extraction ({type(exc).__name__}).")
    return ExtractionResult("failed", note=f"Format non pris en charge : {mime_type}.")


# --- one version --------------------------------------------------------------------


def extract_version(db: Session, version_id: int, storage: FileStorage | None = None) -> DocumentVersion:
    """Extract and save the text of one version, then commit.

    Raises ``LookupError`` for an unknown version and lets ``StorageUnavailable``
    through (a temporary problem: the status stays as it was, SA-49 retries).
    """
    storage = storage if storage is not None else get_storage()
    version = db.get(DocumentVersion, version_id)
    if version is None:
        raise LookupError(f"Document version {version_id} not found.")

    try:
        data = storage.read(version.storage_key)
    except StoredObjectNotFound:
        result = ExtractionResult("failed", note="Fichier introuvable dans le stockage.")
    else:
        result = extract_bytes(data, version.mime_type)

    db.execute(delete(DocumentSection).where(DocumentSection.version_id == version_id))
    for position, section in enumerate(result.sections, start=1):
        db.add(
            DocumentSection(
                version_id=version_id,
                position=position,
                page_number=section.page_number,
                heading=section.heading,
                heading_level=section.heading_level,
                text=section.text,
            )
        )
    version.extraction_status = result.status
    version.extraction_note = result.note
    version.extracted_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(version)
    return version


def main(argv: list[str] | None = None) -> int:
    from app.db import SessionLocal

    ids = [int(value) for value in (argv if argv is not None else sys.argv[1:])]
    if not ids:
        print("Usage: python -m app.services.text_extraction <version_id> [...]")
        return 2
    with SessionLocal() as db:
        for version_id in ids:
            version = extract_version(db, version_id)
            print(f"version {version_id}: {version.extraction_status} {version.extraction_note or ''}".rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
