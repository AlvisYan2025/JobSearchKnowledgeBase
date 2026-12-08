"""S3 blob store: Amazon S3 in the cloud, any S3-compatible server locally.

boto3 is synchronous, so each call runs in a worker thread. That keeps the event
loop free without taking on a second, separately versioned async AWS client.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from jobkb.adapters.blob.base import BlobNotFoundError, BlobRef

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 64 * 1024
_NOT_FOUND_CODES = frozenset({"NoSuchKey", "404", "NotFound"})
_MISSING_BUCKET_CODES = frozenset({"NoSuchBucket", "404", "NotFound"})


def _error_code(error: ClientError) -> str:
    return str(error.response.get("Error", {}).get("Code", ""))


class S3BlobStore:
    def __init__(
        self,
        *,
        bucket: str,
        region: str = "us-east-1",
        endpoint_url: str | None = None,
        public_endpoint_url: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        force_path_style: bool = False,
    ) -> None:
        """
        Leave the credentials unset on AWS: boto3 then uses the task's IAM role.
        ``public_endpoint_url`` is the address clients use when it differs from the
        one this service uses (for example a container-internal hostname).
        """
        self._bucket = bucket
        self._region = region
        config = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path" if force_path_style else "auto"},
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=30,
        )
        session = boto3.session.Session(
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
        )
        self._client: Any = session.client("s3", endpoint_url=endpoint_url, config=config)
        # Presigned URLs embed the host they are signed for, so sign for the public one.
        self._presign_client: Any = (
            session.client("s3", endpoint_url=public_endpoint_url, config=config)
            if public_endpoint_url
            else self._client
        )

    async def put(self, key: str, data: bytes, content_type: str) -> BlobRef:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return BlobRef(key=key, size=len(data))

    async def get(self, key: str) -> AsyncIterator[bytes]:
        try:
            response = await asyncio.to_thread(
                self._client.get_object, Bucket=self._bucket, Key=key
            )
        except ClientError as error:
            if _error_code(error) in _NOT_FOUND_CODES:
                raise BlobNotFoundError(key) from error
            raise
        return self._stream(response["Body"])

    @staticmethod
    async def _stream(body: Any) -> AsyncIterator[bytes]:
        try:
            while chunk := await asyncio.to_thread(body.read, _CHUNK_SIZE):
                yield chunk
        finally:
            await asyncio.to_thread(body.close)

    async def presigned_url(
        self, key: str, expires_in: int, *, download_filename: str | None = None
    ) -> str | None:
        params: dict[str, str] = {"Bucket": self._bucket, "Key": key}
        if download_filename:
            params["ResponseContentDisposition"] = (
                f"attachment; filename*=UTF-8''{quote(download_filename, safe='')}"
            )
        # Signing is local computation; no network call is made.
        url: str = self._presign_client.generate_presigned_url(
            "get_object", Params=params, ExpiresIn=expires_in
        )
        return url

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self._bucket, Key=key)

    async def check(self) -> None:
        await asyncio.to_thread(self._client.head_bucket, Bucket=self._bucket)

    async def ensure_bucket(self) -> None:
        """Create the bucket if it is missing. For local stacks only; on AWS the
        bucket is created by Terraform and the service has no right to create one."""
        try:
            await self.check()
            return
        except ClientError as error:
            if _error_code(error) not in _MISSING_BUCKET_CODES:
                raise

        kwargs: dict[str, Any] = {"Bucket": self._bucket}
        if self._region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": self._region}
        try:
            await asyncio.to_thread(self._client.create_bucket, **kwargs)
            logger.info("created bucket", extra={"bucket": self._bucket})
        except ClientError as error:
            # Another instance starting at the same moment may have won the race.
            if _error_code(error) not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                raise

    async def close(self) -> None:
        await asyncio.to_thread(self._client.close)
        if self._presign_client is not self._client:
            await asyncio.to_thread(self._presign_client.close)
