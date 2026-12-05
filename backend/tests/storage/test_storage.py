"""SA-42 unit tests: keys, memory storage, file checks (no server needed)."""

import io

import pytest

from app.services.document_files import (
    DOCX_MIME,
    PDF_MIME,
    EmptyFile,
    FileTooLarge,
    UnsupportedFileType,
    _spool,
    clean_filename,
    detect_mime_type,
    storage_key,
)
from app.storage import InvalidStorageKey, StoredObjectNotFound, validate_key
from app.storage.memory import MemoryStorage
from tests.storage.files import docx_bytes, pdf_bytes, zip_bytes


@pytest.mark.parametrize(
    "key", ["documents/1/v1/abc.pdf", "documents/12/v3/" + "a" * 64 + ".docx", "a"]
)
def test_valid_keys(key):
    assert validate_key(key) == key


@pytest.mark.parametrize(
    "key",
    [
        "",
        "../secret",
        "documents/../../etc/passwd",
        "/absolute/path.pdf",
        "documents//double.pdf",
        "documents/1/./x.pdf",
        "documents\\windows.pdf",
        "documents/1/x y.pdf",
        "a" * 501,
    ],
)
def test_dangerous_keys_are_refused(key):
    with pytest.raises(InvalidStorageKey):
        validate_key(key)


def test_memory_storage_round_trip():
    storage = MemoryStorage()
    key = "documents/1/v1/x.pdf"
    storage.save(key, io.BytesIO(b"%PDF-1"), size=6, content_type=PDF_MIME)
    assert storage.exists(key)
    assert storage.read(key) == b"%PDF-1"
    assert storage.temporary_url(key).startswith("memory://")
    storage.delete(key)
    storage.delete(key)  # deleting twice is fine
    assert not storage.exists(key)
    with pytest.raises(StoredObjectNotFound):
        storage.read(key)


def test_storage_key_uses_checksum_not_user_name():
    checksum = "f" * 64
    assert storage_key(7, 2, checksum, PDF_MIME) == f"documents/7/v2/{checksum}.pdf"
    assert storage_key(7, 3, checksum, DOCX_MIME).endswith(".docx")
    validate_key(storage_key(7, 2, checksum, PDF_MIME))


@pytest.mark.parametrize(
    ("content", "expected"),
    [(pdf_bytes(), PDF_MIME), (docx_bytes(), DOCX_MIME)],
)
def test_detects_real_type(content, expected):
    data = io.BytesIO(content)
    assert detect_mime_type(data) == expected
    assert data.tell() == 0  # ready to be read again


@pytest.mark.parametrize(
    "content",
    [
        b"MZ\x90\x00 an exe renamed to .pdf",
        b"PK\x03\x04 broken zip",
        zip_bytes(),
        b"<html>not a pdf</html>",
    ],
)
def test_other_types_are_refused(content):
    with pytest.raises(UnsupportedFileType) as error:
        detect_mime_type(io.BytesIO(content))
    assert error.value.status_code == 415


def test_spool_computes_size_and_checksum():
    import hashlib

    content = pdf_bytes() * 1000
    spool, size, checksum = _spool(io.BytesIO(content), max_bytes=len(content))
    try:
        assert size == len(content)
        assert checksum == hashlib.sha256(content).hexdigest()
        assert spool.read() == content
    finally:
        spool.close()


def test_spool_refuses_too_large_file():
    with pytest.raises(FileTooLarge) as error:
        _spool(io.BytesIO(b"x" * 11), max_bytes=10)
    assert error.value.status_code == 413


def test_spool_refuses_empty_file():
    with pytest.raises(EmptyFile):
        _spool(io.BytesIO(b""), max_bytes=10)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Criteres_admission.pdf", "Criteres_admission.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\Desktop\\Règlement.docx", "Règlement.docx"),
        ("", "document"),
        (None, "document"),
        ("bad\x00name.pdf", "badname.pdf"),
    ],
)
def test_clean_filename(name, expected):
    assert clean_filename(name) == expected


def test_clean_filename_is_cut_to_column_size():
    assert len(clean_filename("a" * 300 + ".pdf")) == 255
