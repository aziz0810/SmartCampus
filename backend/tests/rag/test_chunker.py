from app.rag.chunker import chunk_pages
from app.rag.types import ExtractedPage


def test_chunks_respect_size_and_overlap_without_losing_page_metadata():
    text = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    chunks = chunk_pages(
        41,
        [ExtractedPage(text=text, page_number=7, section="Admission")],
        chunk_size=32,
        chunk_overlap=8,
    )

    assert len(chunks) > 1
    assert all(len(chunk.text) <= 32 for chunk in chunks)
    assert all(chunk.document_version_id == 41 for chunk in chunks)
    assert all(chunk.page_number == 7 and chunk.section == "Admission" for chunk in chunks)
    assert any(
        set(chunks[index].text.split()) & set(chunks[index + 1].text.split())
        for index in range(len(chunks) - 1)
    )


def test_chunks_never_cross_page_or_section_boundaries():
    chunks = chunk_pages(
        8,
        [
            ExtractedPage("Première page avec plusieurs mots.", page_number=1, section="A"),
            ExtractedPage("Deuxième page du document.", page_number=2, section="A"),
            ExtractedPage("Section B sur la même page.", page_number=2, section="B"),
        ],
        chunk_size=1200,
        chunk_overlap=200,
    )

    assert [(chunk.page_number, chunk.section) for chunk in chunks] == [
        (1, "A"),
        (2, "A"),
        (2, "B"),
    ]
    assert "Deuxième page" not in chunks[0].text
    assert "Section B" not in chunks[1].text


def test_long_paragraph_without_punctuation_falls_back_to_words():
    chunks = chunk_pages(
        9,
        [ExtractedPage("mot " * 30, page_number=None, section="DOCX section")],
        chunk_size=25,
        chunk_overlap=4,
    )

    assert len(chunks) > 1
    assert all(len(chunk.text) <= 25 for chunk in chunks)
    assert all(chunk.page_number is None for chunk in chunks)
    assert all(chunk.section == "DOCX section" for chunk in chunks)


def test_french_and_arabic_sentence_punctuation_is_preserved():
    text = "Bonjour à tous. Ceci est français ! مرحبا بكم؟ هذا نص عربي۔"
    chunks = chunk_pages(10, [ExtractedPage(text)], chunk_size=35, chunk_overlap=0)

    combined = " ".join(chunk.text for chunk in chunks)
    assert "Bonjour à tous." in combined
    assert "français !" in combined
    assert "بكم؟" in combined
    assert "عربي۔" in combined
    assert all(len(chunk.text) <= 35 for chunk in chunks)


def test_single_line_breaks_keep_table_rows_separate():
    text = "Filière | Tarif\nLicence | 1000 TND\nIngénierie | 1500 TND"

    chunks = chunk_pages(12, [ExtractedPage(text)], chunk_size=1200, chunk_overlap=200)

    assert len(chunks) == 1
    assert chunks[0].text == text
    assert chunks[0].text.splitlines() == [
        "Filière | Tarif",
        "Licence | 1000 TND",
        "Ingénierie | 1500 TND",
    ]


def test_empty_input_is_skipped_and_outputs_are_deterministic():
    pages = [
        ExtractedPage("  \n\n  ", page_number=1),
        ExtractedPage("Stable text. More text.", page_number=2, section="Overview"),
    ]

    first = chunk_pages(11, pages, chunk_size=24, chunk_overlap=3)
    second = chunk_pages(11, pages, chunk_size=24, chunk_overlap=3)

    assert first == second
    assert len(first) == 1
    assert first[0].content_sha256 == "ea2ce54ee542a0f60f3c58738915c837c93df6804ee0cf0a6a8b684976fd416b"


def test_chunk_settings_reject_invalid_overlap():
    import pytest

    with pytest.raises(ValueError):
        chunk_pages(1, [], chunk_size=10, chunk_overlap=10)
