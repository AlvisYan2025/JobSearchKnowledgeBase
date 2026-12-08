"""Integration fixtures: a real Postgres, migrated with Alembic.

By default a throwaway Postgres container is started with Testcontainers. To reuse a
database that is already running, set ``JOBKB_TEST_DATABASE_URL``. That database is
migrated and its tables are emptied between tests, so never point it at real data.
"""

import asyncio
import os
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Iterator
from dataclasses import dataclass
from pathlib import Path

import boto3
import pytest
from alembic import command
from alembic.config import Config
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError
from testcontainers.core.container import DockerContainer

from jobkb.config import Settings
from jobkb.core.db import Database
from jobkb.core.security import ALL_SCOPES, Principal, Scope
from jobkb.models import Base
from jobkb.modules.identity.models import ApiKey, User
from jobkb.modules.identity.service import IdentityService

REPO_ROOT = Path(__file__).resolve().parents[2]
POSTGRES_IMAGE = "postgres:17-alpine"
OBJECT_STORE_IMAGE = "versity/versitygw:v1.12.0"
STARTUP_TIMEOUT_SECONDS = 60.0


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration/" in item.nodeid:
            item.add_marker(pytest.mark.integration)


async def _wait_until_accepting_connections(url: URL) -> None:
    """Postgres restarts once during first-time initialisation, so poll until it answers."""
    database = Database(url, pool_size=1, max_overflow=0)
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    try:
        while True:
            try:
                await database.ping()
                return
            except OSError, DBAPIError:
                if time.monotonic() > deadline:
                    raise
                await asyncio.sleep(0.2)
    finally:
        await database.dispose()


@pytest.fixture(scope="session")
def database_url() -> Iterator[URL]:
    if external := os.environ.get("JOBKB_TEST_DATABASE_URL"):
        yield make_url(external).set(drivername="postgresql+asyncpg")
        return

    container = (
        DockerContainer(POSTGRES_IMAGE)
        .with_env("POSTGRES_USER", "jobkb")
        .with_env("POSTGRES_PASSWORD", "jobkb-test")
        .with_env("POSTGRES_DB", "jobkb_test")
        .with_exposed_ports(5432)
    )
    with container:
        url = URL.create(
            "postgresql+asyncpg",
            username="jobkb",
            password="jobkb-test",
            host=container.get_container_host_ip(),
            port=int(container.get_exposed_port(5432)),
            database="jobkb_test",
        )
        asyncio.run(_wait_until_accepting_connections(url))
        yield url


def alembic_config(url: URL) -> Config:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.attributes["url"] = url
    config.attributes["configure_logging"] = False
    return config


@pytest.fixture(scope="session")
def migrated_database_url(database_url: URL) -> URL:
    """The schema is built by the real migrations, so every test also exercises them."""
    command.upgrade(alembic_config(database_url), "head")
    return database_url


@pytest.fixture(scope="session")
async def database(migrated_database_url: URL) -> AsyncIterator[Database]:
    db = Database(migrated_database_url, pool_size=2, max_overflow=2)
    yield db
    await db.dispose()


@pytest.fixture(autouse=True)
async def _clean_tables(database: Database) -> AsyncIterator[None]:
    yield
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    async with database.session() as session:
        await session.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def blob_root(tmp_path: Path) -> Path:
    return tmp_path / "blobs"


@pytest.fixture
def settings(migrated_database_url: URL, blob_root: Path) -> Settings:
    """By default document files go to a per-test directory; no object store needed."""
    return Settings(
        _env_file=None,
        env="test",
        log_format="console",
        database_url=SecretStr(migrated_database_url.render_as_string(hide_password=False)),
        blob_backend="filesystem",
        blob_fs_root=str(blob_root),
    )


@dataclass(frozen=True)
class ObjectStore:
    endpoint_url: str
    access_key: str
    secret_key: str


def _wait_until_object_store_answers(store: ObjectStore) -> None:
    client = boto3.client(
        "s3",
        endpoint_url=store.endpoint_url,
        aws_access_key_id=store.access_key,
        aws_secret_access_key=store.secret_key,
        region_name="us-east-1",
        config=BotoConfig(retries={"max_attempts": 1}, connect_timeout=2, read_timeout=2),
    )
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while True:
        try:
            client.list_buckets()
            return
        except BotoCoreError, ClientError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)


@pytest.fixture(scope="session")
def object_store() -> Iterator[ObjectStore]:
    """An S3-compatible server. Set JOBKB_TEST_S3_ENDPOINT_URL (plus
    JOBKB_TEST_S3_ACCESS_KEY and JOBKB_TEST_S3_SECRET_KEY) to reuse a running one."""
    if external := os.environ.get("JOBKB_TEST_S3_ENDPOINT_URL"):
        yield ObjectStore(
            endpoint_url=external,
            access_key=os.environ["JOBKB_TEST_S3_ACCESS_KEY"],
            secret_key=os.environ["JOBKB_TEST_S3_SECRET_KEY"],
        )
        return

    access_key, secret_key = "jobkb-test", "jobkb-test-secret"
    container = (
        DockerContainer(OBJECT_STORE_IMAGE)
        .with_env("ROOT_ACCESS_KEY", access_key)
        .with_env("ROOT_SECRET_KEY", secret_key)
        .with_command("posix /tmp")
        .with_exposed_ports(7070)
    )
    with container:
        store = ObjectStore(
            endpoint_url=(
                f"http://{container.get_container_host_ip()}:{container.get_exposed_port(7070)}"
            ),
            access_key=access_key,
            secret_key=secret_key,
        )
        _wait_until_object_store_answers(store)
        yield store


@dataclass(frozen=True)
class Actor:
    """A user together with one of their API keys."""

    user: User
    api_key: ApiKey
    raw_key: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.raw_key}"}

    @property
    def principal(self) -> Principal:
        return Principal(
            user_id=self.user.id,
            api_key_id=self.api_key.id,
            scopes=frozenset(Scope(scope) for scope in self.api_key.scopes),
        )


ActorFactory = Callable[..., Awaitable[Actor]]


@pytest.fixture
def make_actor(database: Database) -> ActorFactory:
    async def _make(
        scopes: Collection[Scope] = ALL_SCOPES,
        *,
        email: str | None = None,
        user: User | None = None,
    ) -> Actor:
        async with database.session() as session:
            service = IdentityService(session)
            if user is None:
                user = await service.create_user(
                    email=email or f"user-{uuid.uuid4().hex[:8]}@example.com",
                    display_name="Test User",
                )
            api_key, raw_key = await service.create_api_key(
                user_id=user.id, name="test-key", scopes=scopes
            )
        return Actor(user=user, api_key=api_key, raw_key=raw_key)

    return _make


@pytest.fixture
async def owner(make_actor: ActorFactory) -> Actor:
    """A user holding a key with every scope."""
    return await make_actor()
