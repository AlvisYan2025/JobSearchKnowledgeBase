from pathlib import Path

import pytest

from jobkb.adapters.blob import BlobNotFoundError
from jobkb.adapters.blob.local_fs import LocalFsBlobStore


@pytest.fixture
def store(tmp_path: Path) -> LocalFsBlobStore:
    return LocalFsBlobStore(tmp_path / "blobs")


async def _read(store: LocalFsBlobStore, key: str) -> bytes:
    return b"".join([chunk async for chunk in await store.get(key)])


async def test_put_then_get_returns_the_same_bytes(store: LocalFsBlobStore) -> None:
    data = bytes(range(256)) * 1000  # larger than one read chunk

    ref = await store.put("users/u1/documents/d1/v1.pdf", data, "application/pdf")

    assert ref.key == "users/u1/documents/d1/v1.pdf"
    assert ref.size == len(data)
    assert await _read(store, ref.key) == data


async def test_put_replaces_existing_content(store: LocalFsBlobStore) -> None:
    await store.put("a/b", b"first", "text/plain")
    await store.put("a/b", b"second", "text/plain")

    assert await _read(store, "a/b") == b"second"


async def test_put_leaves_no_temporary_files_behind(
    store: LocalFsBlobStore, tmp_path: Path
) -> None:
    await store.put("a/b", b"data", "text/plain")

    files = [path.name for path in (tmp_path / "blobs").rglob("*") if path.is_file()]
    assert files == ["b"]


async def test_get_missing_blob_raises_before_streaming(store: LocalFsBlobStore) -> None:
    with pytest.raises(BlobNotFoundError) as raised:
        await store.get("nope/missing")

    assert raised.value.key == "nope/missing"


async def test_delete_removes_the_blob_and_is_idempotent(store: LocalFsBlobStore) -> None:
    await store.put("a/b", b"data", "text/plain")

    await store.delete("a/b")
    await store.delete("a/b")

    with pytest.raises(BlobNotFoundError):
        await store.get("a/b")


@pytest.mark.parametrize(
    "key",
    ["../outside", "a/../../outside", "/etc/passwd", "", "a/\x00b", ".", "a/.."],
)
async def test_keys_cannot_escape_the_storage_root(
    store: LocalFsBlobStore, tmp_path: Path, key: str
) -> None:
    (tmp_path / "outside").write_bytes(b"secret")

    with pytest.raises(ValueError, match="invalid blob key"):
        await store.put(key, b"overwritten", "text/plain")
    with pytest.raises(ValueError, match="invalid blob key"):
        await store.get(key)
    with pytest.raises(ValueError, match="invalid blob key"):
        await store.delete(key)

    assert (tmp_path / "outside").read_bytes() == b"secret"


async def test_presigned_urls_are_not_supported(store: LocalFsBlobStore) -> None:
    await store.put("a/b", b"data", "text/plain")

    assert await store.presigned_url("a/b", 60) is None


async def test_check_creates_the_root_and_passes(tmp_path: Path) -> None:
    store = LocalFsBlobStore(tmp_path / "not" / "yet" / "there")

    await store.check()

    assert (tmp_path / "not" / "yet" / "there").is_dir()
