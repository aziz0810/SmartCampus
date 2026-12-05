"""S3 storage, used with the SeaweedFS container (architecture doc 2).

Objects are private: only clients holding the access key can read them, and
downloads go through short-lived signed links.
"""

from __future__ import annotations

from typing import Any, BinaryIO

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.storage.base import StorageUnavailable, StoredObjectNotFound, validate_key

_NOT_FOUND_CODES = {"404", "NoSuchKey", "NotFound"}
_NO_BUCKET_CODES = {"404", "NoSuchBucket", "NotFound"}


def _error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


class S3Storage:
    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str = "us-east-1",
        public_endpoint_url: str | None = None,
        connect_timeout_seconds: float = 5.0,
    ) -> None:
        self.bucket = bucket
        config = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=connect_timeout_seconds,
            retries={"max_attempts": 2, "mode": "standard"},
        )
        common: dict[str, Any] = {
            "aws_access_key_id": access_key,
            "aws_secret_access_key": secret_key,
            "region_name": region,
            "config": config,
        }
        self._client = boto3.client("s3", endpoint_url=endpoint_url, **common)
        # Signed links must use the address the browser can reach (inside
        # Docker the backend talks to http://seaweedfs:8333 instead).
        self._link_client = (
            boto3.client("s3", endpoint_url=public_endpoint_url, **common)
            if public_endpoint_url and public_endpoint_url != endpoint_url
            else self._client
        )
        self._bucket_ready = False

    def ensure_bucket(self) -> None:
        """Create the bucket on first use if it does not exist yet."""
        if self._bucket_ready:
            return
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if _error_code(exc) not in _NO_BUCKET_CODES:
                raise StorageUnavailable(f"Storage refused access: {_error_code(exc)}") from exc
            try:
                self._client.create_bucket(Bucket=self.bucket)
            except (BotoCoreError, ClientError) as create_exc:
                raise StorageUnavailable("Cannot create the storage bucket.") from create_exc
        except BotoCoreError as exc:
            raise StorageUnavailable("Storage service is unreachable.") from exc
        self._bucket_ready = True

    def save(self, key: str, data: BinaryIO, *, size: int, content_type: str) -> None:
        validate_key(key)
        self.ensure_bucket()
        try:
            self._client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentLength=size,
                ContentType=content_type,
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageUnavailable("Could not store the file.") from exc

    def read(self, key: str) -> bytes:
        validate_key(key)
        self.ensure_bucket()
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=key)
            return response["Body"].read()
        except ClientError as exc:
            if _error_code(exc) in _NOT_FOUND_CODES:
                raise StoredObjectNotFound(key) from exc
            raise StorageUnavailable("Could not read the file.") from exc
        except BotoCoreError as exc:
            raise StorageUnavailable("Could not read the file.") from exc

    def exists(self, key: str) -> bool:
        validate_key(key)
        self.ensure_bucket()
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            if _error_code(exc) in _NOT_FOUND_CODES:
                return False
            raise StorageUnavailable("Could not check the file.") from exc
        except BotoCoreError as exc:
            raise StorageUnavailable("Could not check the file.") from exc

    def delete(self, key: str) -> None:
        validate_key(key)
        self.ensure_bucket()
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise StorageUnavailable("Could not delete the file.") from exc

    def temporary_url(self, key: str, *, expires_seconds: int = 300) -> str:
        if not self.exists(key):
            raise StoredObjectNotFound(key)
        return self._link_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_seconds,
        )
