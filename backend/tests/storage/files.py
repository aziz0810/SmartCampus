"""Small valid files for the SA-42 tests."""

import io
import zipfile


def pdf_bytes(text: str = "SmartCampus") -> bytes:
    return f"%PDF-1.4\n% {text}\n%%EOF\n".encode()


def docx_bytes(text: str = "SmartCampus") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        # ZIP members default to the current timestamp, which made identical
        # generated DOCX inputs hash differently on repeated uploads.
        timestamp = (1980, 1, 1, 0, 0, 0)
        archive.writestr(zipfile.ZipInfo("[Content_Types].xml", timestamp), "<Types/>")
        archive.writestr(
            zipfile.ZipInfo("word/document.xml", timestamp),
            f"<w:document>{text}</w:document>",
        )
    return buffer.getvalue()


def zip_bytes() -> bytes:
    """A zip that is not a Word document."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("notes.txt", "hello")
    return buffer.getvalue()
