"""In-memory storage for tests: same behaviour as the real one, no server."""

from __future__ import annotations

from typing import BinaryIO

from app.storage.base import StoredObjectNotFound, validate_key


class MemoryStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def save(self, key: str, data: BinaryIO, *, size: int, content_type: str) -> None:
        content = data.read(size)
        self.objects[validate_key(key)] = (content, content_type)

    def read(self, key: str) -> bytes:
        try:
            return self.objects[validate_key(key)][0]
        except KeyError:
            raise StoredObjectNotFound(key) from None

    def exists(self, key: str) -> bool:
        return validate_key(key) in self.objects

    def delete(self, key: str) -> None:
        self.objects.pop(validate_key(key), None)

    def temporary_url(self, key: str, *, expires_seconds: int = 300) -> str:
        if not self.exists(key):
            raise StoredObjectNotFound(key)
        return f"memory://{key}?expires={expires_seconds}"
