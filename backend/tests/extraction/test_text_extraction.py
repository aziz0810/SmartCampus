"""SA-44: text extraction from PDF and DOCX (parsers only, no database)."""

from __future__ import annotations

import io

import pytest

from app.services import text_extraction
from app.services.document_files import DOCX_MIME, PDF_MIME
from app.services.text_extraction import clean_text, extract_bytes, extract_docx, extract_pdf
from tests.extraction.samples import encrypted, make_docx, make_pdf, with_bookmarks

ADMISSION = ["Conditions d'admission", "Le candidat doit être titulaire du bac-", "calauréat."]
FRAIS = ["Frais d'inscription : 3 500 DT (par an)"]


# --- cleaning -----------------------------------------------------------------------


def test_clean_text_joins_cut_words_and_spaces():
    raw = "Le  candidat doit être titulaire du bac-\n  calauréat.\r\n\n\n\nFin\x00 "
    assert clean_text(raw) == "Le candidat doit être titulaire du baccalauréat.\n\nFin"


def test_clean_text_keeps_real_hyphens_and_capitals():
    # "Sfax-\nNord" is a name, not a cut word: the next line starts with a capital.
    assert clean_text("Ben Arous et Sfax-\nNord") == "Ben Arous et Sfax-\nNord"
    assert clean_text("e-mail") == "e-mail"


# --- PDF ----------------------------------------------------------------------------


def test_pdf_one_section_per_page_in_order():
    result = extract_pdf(make_pdf([ADMISSION, FRAIS]))
    assert result.status == "ok"
    assert result.note is None
    assert [s.page_number for s in result.sections] == [1, 2]
    assert result.sections[0].text == (
        "Conditions d'admission\nLe candidat doit être titulaire du baccalauréat."
    )
    assert result.sections[1].text == "Frais d'inscription : 3 500 DT (par an)"
    assert all(s.heading is None for s in result.sections)


def test_pdf_bookmarks_become_headings():
    pdf = with_bookmarks(make_pdf([ADMISSION, FRAIS, ["Annexe"]]), [("Admission", 0, [("Frais", 1)])])
    sections = extract_pdf(pdf).sections
    assert [(s.heading, s.heading_level) for s in sections] == [
        ("Admission", 1),
        ("Frais", 2),
        (None, None),
    ]


def test_pdf_blank_pages_make_it_partial():
    result = extract_pdf(make_pdf([ADMISSION, [], FRAIS, []]))
    assert result.status == "partial"
    assert result.note == "Pages sans texte : 2, 4 (document scanné ?)."
    assert [s.page_number for s in result.sections] == [1, 3]


def test_pdf_without_any_text_fails():
    result = extract_pdf(make_pdf([[], []]))
    assert result.status == "failed"
    assert result.sections == []
    assert "Pages sans texte : 1, 2" in result.note


def test_pdf_with_password_fails():
    result = extract_pdf(encrypted(make_pdf([ADMISSION]), "secret"))
    assert result.status == "failed"
    assert result.note == "PDF protégé par mot de passe."


def test_pdf_protected_without_password_is_read():
    # Only printing/copying restricted: opens with an empty password.
    result = extract_pdf(encrypted(make_pdf([ADMISSION]), ""))
    assert result.status == "ok"
    assert "baccalauréat" in result.sections[0].text


def test_broken_pdf_fails():
    result = extract_pdf(b"%PDF-1.4 pas un vrai PDF")
    assert result.status == "failed"
    assert result.note.startswith("Fichier PDF illisible")


def test_pdf_page_limit(monkeypatch):
    monkeypatch.setattr(text_extraction, "MAX_PDF_PAGES", 2)
    result = extract_pdf(make_pdf([ADMISSION, FRAIS, ["Page 3"]]))
    assert result.status == "partial"
    assert len(result.sections) == 2
    assert "2 premières pages sur 3" in result.note


# --- DOCX ---------------------------------------------------------------------------


def test_docx_sections_follow_word_headings():
    docx = make_docx(
        [
            ("p", "Préambule du règlement."),
            ("h1", "Article 1 : Admission"),
            ("p", "Le candidat doit être titulaire du baccalauréat."),
            ("h2", "1.1 Pièces à fournir"),
            ("p", "Copie de la CIN."),
            ("h1", "Article 2 : Frais"),
            ("table", [["Niveau", "Frais"], ["Licence", "3 500 DT"]]),
        ]
    )
    result = extract_docx(docx)
    assert result.status == "ok"
    assert [(s.heading, s.heading_level, s.text) for s in result.sections] == [
        (None, None, "Préambule du règlement."),
        ("Article 1 : Admission", 1, "Le candidat doit être titulaire du baccalauréat."),
        ("1.1 Pièces à fournir", 2, "Copie de la CIN."),
        ("Article 2 : Frais", 1, "Niveau | Frais\nLicence | 3 500 DT"),
    ]
    assert all(s.page_number is None for s in result.sections)


def test_docx_title_style_and_heading_without_text():
    docx = make_docx([("title", "Règlement intérieur"), ("h1", "Vide"), ("h1", "Article"), ("p", "Texte")])
    result = extract_docx(docx)
    assert [(s.heading, s.heading_level, s.text) for s in result.sections] == [
        ("Règlement intérieur", 1, ""),
        ("Vide", 1, ""),
        ("Article", 1, "Texte"),
    ]


def test_docx_merged_cells_not_repeated():
    from docx import Document

    document = Document()
    table = document.add_table(rows=2, cols=3)
    table.cell(0, 0).merge(table.cell(0, 2)).text = "Frais 2026"
    for col, value in enumerate(["L1", "L2", "L3"]):
        table.cell(1, col).text = value
    out = io.BytesIO()
    document.save(out)
    assert extract_docx(out.getvalue()).sections[0].text == "Frais 2026\nL1 | L2 | L3"


def test_empty_docx_fails():
    result = extract_docx(make_docx([("p", "   ")]))
    assert result.status == "failed"
    assert result.note == "Aucun texte trouvé dans le document."


def test_broken_docx_fails():
    result = extract_docx(b"PK\x03\x04 pas un vrai docx")
    assert result.status == "failed"
    assert result.note.startswith("Fichier DOCX illisible")


def test_docx_too_big_once_unzipped(monkeypatch):
    monkeypatch.setattr(text_extraction, "MAX_DOCX_UNCOMPRESSED_BYTES", 1000)
    result = extract_docx(make_docx([("p", "x" * 5000)]))
    assert result.status == "failed"
    assert "trop volumineux" in result.note


# --- dispatch -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "mime"),
    [(make_pdf([FRAIS]), PDF_MIME), (make_docx([("p", "Frais")]), DOCX_MIME)],
)
def test_extract_bytes_by_mime_type(data, mime):
    assert extract_bytes(data, mime).status == "ok"


def test_unknown_format_fails():
    assert extract_bytes(b"abc", "text/plain").note == "Format non pris en charge : text/plain."


def test_parser_crash_is_a_failure_not_an_exception(monkeypatch):
    def boom(data):
        raise RuntimeError("bug")

    monkeypatch.setattr(text_extraction, "extract_pdf", boom)
    result = extract_bytes(b"%PDF", PDF_MIME)
    assert result.status == "failed"
    assert "RuntimeError" in result.note
