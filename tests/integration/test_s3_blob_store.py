"""The S3 adapter against a real S3-compatible server (Versity S3 Gateway)."""

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from botocore.exceptions import ClientError

from jobkb.adapters.blob import BlobNotFoundError
from jobkb.adapters.blob.s3 import S3BlobStore
from tests.integration.conftest import ObjectStore


def _store(object_store: ObjectStore, bucket: str, **overrides: str) -> S3BlobStore:
    return S3BlobStore(
        bucket=bucket,
        endpoint_url=object_store.endpoint_url,
        access_key_id=overrides.get("access_key_id", object_store.access_key),
        secret_access_key=overrides.get("secret_access_key", object_store.secret_key),
        force_path_style=True,
    )


@pytest.fixture
async def store(object_store: ObjectStore) -> AsyncIterator[S3BlobStore]:
    blob_store = _store(object_store, f"test-{uuid.uuid4().hex[:12]}")
    await blob_store.ensure_bucket()
    yield blob_store
    await blob_store.close()


async def _read(store: S3BlobStore, key: str) -> bytes:
    return b"".join([chunk async for chunk in await store.get(key)])


async def test_put_then_get_returns_the_same_bytes(store: S3BlobStore) -> None:
    data = bytes(range(256)) * 1000  # larger than one read chunk

    ref = await store.put("users/u1/documents/d1/v1.pdf", data, "application/pdf")

    assert ref.size == len(data)
    assert await _read(store, ref.key) == data


async def test_put_replaces_existing_content(store: S3BlobStore) -> None:
    await store.put("a/b", b"first", "text/plain")
    await store.put("a/b", b"second", "text/plain")

    assert await _read(store, "a/b") == b"second"


async def test_get_missing_blob_raises_before_streaming(store: S3BlobStore) -> None:
    with pytest.raises(BlobNotFoundError):
        await store.get("nope/missing")


async def test_delete_removes_the_blob_and_is_idempotent(store: S3BlobStore) -> None:
    await store.put("a/b", b"data", "text/plain")

    await store.delete("a/b")
    await store.delete("a/b")

    with pytest.raises(BlobNotFoundError):
        await store.get("a/b")


async def test_presigned_url_grants_direct_access_without_credentials(
    store: S3BlobStore,
) -> None:
    await store.put("a/resume.pdf", b"pdf-bytes", "application/pdf")

    url = await store.presigned_url("a/resume.pdf", 60, download_filename="Résumé 2026.pdf")

    assert url is not None
    async with httpx.AsyncClient() as http:
        response = await http.get(url)
        unsigned = await http.get(url.split("?")[0])
    assert response.status_code == 200
    assert response.content == b"pdf-bytes"
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]
    assert "R%C3%A9sum%C3%A9%202026.pdf" in response.headers["content-disposition"]
    # Without the signature the object is not readable.
    assert unsigned.status_code == 403


async def test_presigned_url_uses_the_public_endpoint_when_configured(
    object_store: ObjectStore,
) -> None:
    store = S3BlobStore(
        bucket="any",
        endpoint_url=object_store.endpoint_url,
        public_endpoint_url="https://files.example.com",
        access_key_id=object_store.access_key,
        secret_access_key=object_store.secret_key,
        force_path_style=True,
    )

    url = await store.presigned_url("a/b", 60)

    assert url is not None
    assert url.startswith("https://files.example.com/any/a/b?")
    await store.close()


async def test_check_passes_for_an_existing_bucket_and_fails_for_a_missing_one(
    store: S3BlobStore, object_store: ObjectStore
) -> None:
    await store.check()

    missing = _store(object_store, f"missing-{uuid.uuid4().hex[:12]}")
    with pytest.raises(ClientError):
        await missing.check()
    await missing.close()


async def test_ensure_bucket_creates_once_and_is_then_a_no_op(object_store: ObjectStore) -> None:
    store = _store(object_store, f"fresh-{uuid.uuid4().hex[:12]}")

    await store.ensure_bucket()
    await store.put("kept", b"data", "text/plain")
    await store.ensure_bucket()

    assert await _read(store, "kept") == b"data"
    await store.close()


async def test_wrong_credentials_are_an_error_not_a_missing_blob(
    object_store: ObjectStore, store: S3BlobStore
) -> None:
    await store.put("a/b", b"data", "text/plain")
    intruder = S3BlobStore(
        bucket=store._bucket,
        endpoint_url=object_store.endpoint_url,
        access_key_id=object_store.access_key,
        secret_access_key="not-the-secret",
        force_path_style=True,
    )

    with pytest.raises(ClientError) as raised:
        await intruder.get("a/b")

    assert not isinstance(raised.value, BlobNotFoundError)
    await intruder.close()
