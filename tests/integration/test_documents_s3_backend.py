"""The whole documents flow with the S3 backend, as it runs in Docker and on AWS."""

import uuid

import httpx
import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.engine import URL

from jobkb.config import Settings
from tests.integration.conftest import Actor, ObjectStore
from tests.support.files import PDF_TYPE, make_pdf


@pytest.fixture
def settings(migrated_database_url: URL, object_store: ObjectStore) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        log_format="console",
        database_url=SecretStr(migrated_database_url.render_as_string(hide_password=False)),
        blob_backend="s3",
        s3_bucket=f"jobkb-test-{uuid.uuid4().hex[:12]}",
        s3_endpoint_url=object_store.endpoint_url,
        s3_access_key_id=SecretStr(object_store.access_key),
        s3_secret_access_key=SecretStr(object_store.secret_key),
        s3_force_path_style=True,
        s3_auto_create_bucket=True,
    )


async def test_upload_download_presign_and_delete_through_s3(
    client: AsyncClient, owner: Actor
) -> None:
    pdf = make_pdf("Stored in object storage")

    # Startup created the bucket, and readiness reflects the object store.
    ready = await client.get("/readyz")
    assert ready.json() == {"status": "ok", "checks": {"database": "ok", "blob_store": "ok"}}

    created = await client.post(
        "/v1/documents",
        headers=owner.headers,
        files={"file": ("resume.pdf", pdf, PDF_TYPE)},
        data={"kind": "resume"},
    )
    assert created.status_code == 201
    document_id = created.json()["id"]

    download = await client.get(f"/v1/documents/{document_id}/download", headers=owner.headers)
    assert download.status_code == 200
    assert download.content == pdf

    link = await client.get(f"/v1/documents/{document_id}/download-url", headers=owner.headers)
    assert link.status_code == 200
    assert link.json()["expires_in"] == 300
    async with httpx.AsyncClient() as direct:
        fetched = await direct.get(link.json()["url"])
    assert fetched.status_code == 200
    assert fetched.content == pdf

    deleted = await client.delete(
        f"/v1/documents/{document_id}", headers=owner.headers, params={"permanent": "true"}
    )
    assert deleted.status_code == 204
    async with httpx.AsyncClient() as direct:
        # The link is still within its lifetime, but the object itself is gone.
        after_delete = await direct.get(link.json()["url"])
    assert after_delete.status_code == 404


async def test_readiness_fails_when_the_bucket_is_missing(
    client: AsyncClient, settings: Settings, object_store: ObjectStore
) -> None:
    import boto3

    boto3.client(
        "s3",
        endpoint_url=object_store.endpoint_url,
        aws_access_key_id=object_store.access_key,
        aws_secret_access_key=object_store.secret_key,
        region_name="us-east-1",
    ).delete_bucket(Bucket=settings.s3_bucket)

    ready = await client.get("/readyz")

    assert ready.status_code == 503
    assert ready.json()["checks"] == {"database": "ok", "blob_store": "failed"}
