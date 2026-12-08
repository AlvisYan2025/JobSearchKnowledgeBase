"""The blob storage port.

Domain code depends on this protocol only. Whether bytes end up in Amazon S3, an
S3-compatible server or a local directory is decided by configuration.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class BlobRef:
    key: str
    size: int


class BlobNotFoundError(Exception):
    def __init__(self, key: str) -> None:
        super().__init__(f"blob not found: {key}")
        self.key = key


class BlobStore(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> BlobRef:
        """Store ``data`` under ``key``, replacing anything already there."""
        ...

    async def get(self, key: str) -> AsyncIterator[bytes]:
        """Return the blob's content as a stream of chunks.

        Raises ``BlobNotFoundError`` here, before any chunk is produced, so callers
        can still turn it into a proper error response.
        """
        ...

    async def presigned_url(
        self, key: str, expires_in: int, *, download_filename: str | None = None
    ) -> str | None:
        """A time-limited URL for fetching the blob directly, or None if unsupported."""
        ...

    async def delete(self, key: str) -> None:
        """Remove the blob. Deleting a blob that does not exist is not an error."""
        ...

    async def check(self) -> None:
        """Raise if the store is not usable. Used by the readiness probe."""
        ...

    async def close(self) -> None: ...
