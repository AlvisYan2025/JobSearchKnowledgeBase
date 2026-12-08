"""The migrations are the source of truth for the schema; these tests keep them honest."""

import asyncio
from collections.abc import Callable

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from jobkb.models import Base
from tests.integration.conftest import alembic_config


def _inspect[T](url: URL, fn: Callable[[Connection], T]) -> T:
    async def run() -> T:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as connection:
                return await connection.run_sync(fn)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _schema_diff(connection: Connection) -> list[object]:
    context = MigrationContext.configure(connection, opts={"compare_type": True})
    return list(compare_metadata(context, Base.metadata))


def _table_names(connection: Connection) -> set[str]:
    return set(inspect(connection).get_table_names())


def test_migrations_produce_exactly_the_schema_the_models_describe(
    migrated_database_url: URL,
) -> None:
    diff = _inspect(migrated_database_url, _schema_diff)

    assert diff == [], (
        "Models and migrations have drifted apart. "
        "Run 'make migration m=\"describe the change\"' and review the result."
    )


def test_there_is_a_single_migration_head() -> None:
    script = ScriptDirectory.from_config(alembic_config(URL.create("postgresql+asyncpg")))

    assert len(script.get_heads()) == 1


def test_migrations_can_be_rolled_back_and_reapplied(migrated_database_url: URL) -> None:
    config = alembic_config(migrated_database_url)

    command.downgrade(config, "base")
    try:
        assert _inspect(migrated_database_url, _table_names) == {"alembic_version"}
    finally:
        command.upgrade(config, "head")

    assert {"users", "api_keys"} <= _inspect(migrated_database_url, _table_names)
