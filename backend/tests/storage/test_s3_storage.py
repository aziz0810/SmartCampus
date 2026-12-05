"""SA-42 integration tests against the SeaweedFS container.

Skipped when S3_ACCESS_KEY/S3_SECRET_KEY are not set or SeaweedFS is not
running (``docker compose up -d seaweedfs``).
"""

import io
import os
import urllib.error
import urllib.request
import uuid

import pytest

from app.storage import StorageUnavailable, StoredObjectNotFound
from app.storage.s3 import S3Storage


def _storage(**overrides) -> S3Storage:
    values = {
        "endpoint_url": os.environ.get("S3_ENDPOINT_URL", "http://localhost:8333"),
        "access_key": os.environ.get("S3_ACCESS_KEY", ""),
        "secret_key": os.environ.get("S3_SECRET_KEY", ""),
        "bucket": "smartcampus-test",
        "connect_timeout_seconds": 2,
    }
    values.update(overrides)
    return S3Storage(**values)


@pytest.fixture(scope="module")
def storage() -> S3Storage:
    if not (os.environ.get("S3_ACCESS_KEY") and os.environ.get("S3_SECRET_KEY")):
        pytest.skip("S3_ACCESS_KEY / S3_SECRET_KEY not configured")
    storage = _storage()
    try:
        storage.ensure_bucket()
    except StorageUnavailable:
        pytest.skip("SeaweedFS is not reachable")
    return storage


@pytest.fixture
def key():
    return f"tests/{uuid.uuid4().hex}/file.pdf"


def test_save_read_link_delete(storage, key):
    content = b"%PDF-1.4 SA-42 test"
    storage.save(key, io.BytesIO(content), size=len(content), content_type="application/pdf")
    try:
        assert storage.exists(key)
        assert storage.read(key) == content
        with urllib.request.urlopen(storage.temporary_url(key, expires_seconds=60)) as response:
            assert response.read() == content
    finally:
        storage.delete(key)
    assert not storage.exists(key)


def test_files_are_private(storage, key):
    content = b"%PDF-1.4 private"
    storage.save(key, io.BytesIO(content), size=len(content), content_type="application/pdf")
    try:
        url = f"{storage._client.meta.endpoint_url}/{storage.bucket}/{key}"
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(url)
        assert error.value.code == 403
    finally:
        storage.delete(key)


def test_missing_object(storage, key):
    assert not storage.exists(key)
    with pytest.raises(StoredObjectNotFound):
        storage.read(key)
    with pytest.raises(StoredObjectNotFound):
        storage.temporary_url(key)
    storage.delete(key)  # no error


def test_wrong_key_is_refused(storage):
    bad = _storage(access_key="wrong-access-key", secret_key="wrong-secret-key-1234")
    with pytest.raises(StorageUnavailable):
        bad.ensure_bucket()


def test_unreachable_server():
    storage = _storage(endpoint_url="http://127.0.0.1:9", access_key="x", secret_key="y")
    with pytest.raises(StorageUnavailable):
        storage.ensure_bucket()
