"""File storage (SA-42): SeaweedFS through S3, or memory in tests."""

from __future__ import annotations

from functools import lru_cache

from app.storage.base import (
    FileStorage,
    InvalidStorageKey,
    StorageError,
    StorageUnavailable,
    StoredObjectNotFound,
    validate_key,
)

__all__ = [
    "FileStorage",
    "InvalidStorageKey",
    "StorageError",
    "StorageUnavailable",
    "StoredObjectNotFound",
    "get_storage",
    "validate_key",
]


@lru_cache(maxsize=1)
def get_storage() -> FileStorage:
    """The configured storage (S3_* settings in .env)."""
    from app.config import settings
    from app.storage.s3 import S3Storage

    if settings.s3_access_key is None or settings.s3_secret_key is None:
        raise StorageUnavailable("S3_ACCESS_KEY and S3_SECRET_KEY must be set in .env.")
    return S3Storage(
        endpoint_url=settings.s3_endpoint_url,
        public_endpoint_url=settings.s3_public_endpoint_url,
        access_key=settings.s3_access_key.get_secret_value(),
        secret_key=settings.s3_secret_key.get_secret_value(),
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
