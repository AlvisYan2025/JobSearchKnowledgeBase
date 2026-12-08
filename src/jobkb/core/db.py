"""Database engine, declarative base and transactional sessions."""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import DateTime, MetaData, func, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

logger = logging.getLogger(__name__)

# Deterministic constraint names keep Alembic migrations stable and reversible.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def new_id() -> uuid.UUID:
    """UUIDv7: globally unique and time-ordered, so primary-key indexes stay compact."""
    return uuid.uuid7()


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now()
    )


Hook = Callable[[], Awaitable[None]]

_ON_COMMIT = "jobkb_on_commit"
_ON_ROLLBACK = "jobkb_on_rollback"


def on_commit(session: AsyncSession, hook: Hook) -> None:
    """Run ``hook`` once the session's transaction has been committed.

    For side effects outside the database that must not happen unless the change is
    durable, such as deleting a file after its row is gone.
    """
    session.info.setdefault(_ON_COMMIT, []).append(hook)


def on_rollback(session: AsyncSession, hook: Hook) -> None:
    """Run ``hook`` if the session's transaction is rolled back.

    For undoing side effects made ahead of the commit, such as removing a file that
    was uploaded for a row which then never got saved.
    """
    session.info.setdefault(_ON_ROLLBACK, []).append(hook)


async def _run_hooks(session: AsyncSession, name: str) -> None:
    for hook in session.info.pop(name, []):
        try:
            await hook()
        except Exception:
            # The transaction outcome is already decided; a failing hook must not
            # change what the caller is told about it.
            logger.exception("transaction hook failed", extra={"hook": name})


class Database:
    """Owns the connection pool and hands out transactional sessions."""

    def __init__(
        self,
        url: URL,
        *,
        pool_size: int = 5,
        max_overflow: int = 10,
        echo: bool = False,
    ) -> None:
        self.engine: AsyncEngine = create_async_engine(
            url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=True,  # survive database restarts and idle-connection reaping
            echo=echo,
        )
        self._sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """One unit of work: commit if the block succeeds, roll back if it raises."""
        async with self._sessionmaker() as session:
            try:
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                await _run_hooks(session, _ON_ROLLBACK)
                raise
            await _run_hooks(session, _ON_COMMIT)

    async def ping(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()
