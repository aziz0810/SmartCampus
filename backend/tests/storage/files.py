"""Small valid files for the SA-42 tests."""

import io
import zipfile


def pdf_bytes(text: str = "SmartCampus") -> bytes:
    return f"%PDF-1.4\n% {text}\n%%EOF\n".encode()


def docx_bytes(text: str = "SmartCampus") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", f"<w:document>{text}</w:document>")
    return buffer.getvalue()


def zip_bytes() -> bytes:
    """A zip that is not a Word document."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("notes.txt", "hello")
    return buffer.getvalue()
