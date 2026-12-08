"""Filesystem blob store, for running without Docker or any object storage."""

import asyncio
import contextlib
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import BinaryIO

from jobkb.adapters.blob.base import BlobNotFoundError, BlobRef

_CHUNK_SIZE = 64 * 1024


class LocalFsBlobStore:
    def __init__(self, root: Path | str) -> None:
        self._root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        """Map a key to a path, refusing anything that would escape the root."""
        if not key or key.startswith("/") or "\x00" in key:
            raise ValueError(f"invalid blob key: {key!r}")
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root) or path == self._root:
            raise ValueError(f"invalid blob key: {key!r}")
        return path

    async def put(self, key: str, data: bytes, content_type: str) -> BlobRef:
        path = self._path(key)
        await asyncio.to_thread(self._write_atomically, path, data)
        return BlobRef(key=key, size=len(data))

    @staticmethod
    def _write_atomically(path: Path, data: bytes) -> None:
        # Write to a temporary file and rename, so a reader never sees a partial blob
        # and a crash mid-write leaves the previous content intact.
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temp_name)
            raise

    async def get(self, key: str) -> AsyncIterator[bytes]:
        path = self._path(key)
        try:
            handle = await asyncio.to_thread(path.open, "rb")
        except (FileNotFoundError, IsADirectoryError) as exc:
            raise BlobNotFoundError(key) from exc
        return self._stream(handle)

    @staticmethod
    async def _stream(handle: BinaryIO) -> AsyncIterator[bytes]:
        try:
            while chunk := await asyncio.to_thread(handle.read, _CHUNK_SIZE):
                yield chunk
        finally:
            await asyncio.to_thread(handle.close)

    async def presigned_url(
        self, key: str, expires_in: int, *, download_filename: str | None = None
    ) -> str | None:
        return None  # nothing serves these files directly; download through the API

    async def delete(self, key: str) -> None:
        path = self._path(key)

        def remove() -> None:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()

        await asyncio.to_thread(remove)

    async def check(self) -> None:
        def probe() -> None:
            self._root.mkdir(parents=True, exist_ok=True)
            if not os.access(self._root, os.R_OK | os.W_OK):
                raise PermissionError(f"blob root is not readable and writable: {self._root}")

        await asyncio.to_thread(probe)

    async def close(self) -> None:
        return None
