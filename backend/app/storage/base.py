"""SA-42: the storage interface for uploaded files.

Files live outside PostgreSQL (architecture doc 2: "le fichier va dans le
stockage, ses métadonnées dans PostgreSQL"); the database only keeps the
object key. Every backend implements the same small interface, so the
services never depend on SeaweedFS directly.
"""

from __future__ import annotations

import re
from typing import BinaryIO, Protocol

MAX_KEY_LENGTH = 500  # document_version.storage_key is String(500)
_KEY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*")


class StorageError(Exception):
    """Base class for storage failures."""


class StorageUnavailable(StorageError):
    """The storage service cannot be reached or refused the request."""


class StoredObjectNotFound(StorageError):
    """No object is stored under this key."""


class InvalidStorageKey(StorageError, ValueError):
    """The key could escape its folder or is not a plain relative path."""


def validate_key(key: str) -> str:
    """Accept only plain relative keys such as ``documents/12/v3/<sha>.pdf``.

    Keys are built by our code, never taken from a user's file name; this
    check is a second barrier against ``..``, absolute paths and odd characters.
    """
    if (
        not key
        or len(key) > MAX_KEY_LENGTH
        or not _KEY_PATTERN.fullmatch(key)
        or any(part in {".", ".."} for part in key.split("/"))
    ):
        raise InvalidStorageKey(f"Invalid storage key: {key!r}")
    return key


class FileStorage(Protocol):
    """Where uploaded files are kept. Keys are checked with ``validate_key``."""

    def save(self, key: str, data: BinaryIO, *, size: int, content_type: str) -> None:
        """Store ``size`` bytes read from ``data`` under ``key`` (overwrites)."""

    def read(self, key: str) -> bytes:
        """Return the stored bytes. Raises ``StoredObjectNotFound``."""

    def exists(self, key: str) -> bool:
        """Whether an object is stored under ``key``."""

    def delete(self, key: str) -> None:
        """Remove the object; deleting a missing key is not an error."""

    def temporary_url(self, key: str, *, expires_seconds: int = 300) -> str:
        """A link that downloads the object for a short time (doc 3: 5 min)."""
