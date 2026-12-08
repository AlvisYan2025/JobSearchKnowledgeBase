"""Idempotent writes.

Agents retry. A client that sends ``Idempotency-Key: <unique value>`` with a POST gets
exactly-once behaviour: the first request does the work and its response is stored;
any repeat with the same key and the same payload gets that stored response back
(marked ``Idempotent-Replayed: true``) without doing the work again.

The key record is written in the same database transaction as the work itself, so
either both are saved or neither is, and a concurrent duplicate waits for the first
request to finish instead of racing it.
"""

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, delete, func, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from jobkb.core.db import Base, new_id, utcnow
from jobkb.core.errors import UnprocessableError

IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"
MAX_KEY_LENGTH = 255


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("user_id", "key"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(MAX_KEY_LENGTH))
    fingerprint: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


def request_fingerprint(method: str, path: str, payload: Any) -> str:
    canonical = json.dumps([method.upper(), path, payload], sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


class Idempotency:
    def __init__(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        key: str | None,
        method: str,
        path: str,
        ttl: timedelta = timedelta(hours=24),
    ) -> None:
        self._session = session
        self._user_id = user_id
        self._key = key
        self._method = method
        self._path = path
        self._ttl = ttl

    async def run[T: BaseModel](
        self,
        *,
        payload: Any,
        status_code: int,
        action: Callable[[], Awaitable[T]],
    ) -> JSONResponse:
        """Run ``action`` once per key. ``payload`` identifies what the request asks for."""
        if self._key is None:
            result = await action()
            return JSONResponse(result.model_dump(mode="json"), status_code=status_code)

        fingerprint = request_fingerprint(self._method, self._path, payload)

        # Expired keys may be reused.
        await self._session.execute(
            delete(IdempotencyRecord).where(
                IdempotencyRecord.user_id == self._user_id,
                IdempotencyRecord.key == self._key,
                IdempotencyRecord.created_at < utcnow() - self._ttl,
            )
        )

        # Claim the key. If another request holds it in an open transaction, this
        # statement waits for that transaction and then reports a conflict.
        claimed_id = await self._session.scalar(
            insert(IdempotencyRecord)
            .values(id=new_id(), user_id=self._user_id, key=self._key, fingerprint=fingerprint)
            .on_conflict_do_nothing(index_elements=["user_id", "key"])
            .returning(IdempotencyRecord.id)
        )

        if claimed_id is None:
            return await self._replay(fingerprint)

        result = await action()
        body = result.model_dump(mode="json")
        record = await self._session.get_one(IdempotencyRecord, claimed_id)
        record.status_code = status_code
        record.response_body = body
        return JSONResponse(body, status_code=status_code)

    async def _replay(self, fingerprint: str) -> JSONResponse:
        record = (
            await self._session.scalars(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.user_id == self._user_id,
                    IdempotencyRecord.key == self._key,
                )
            )
        ).one()

        if record.fingerprint != fingerprint:
            raise UnprocessableError(
                "This Idempotency-Key was already used for a different request. "
                "Use a new key for each distinct operation.",
                code="idempotency_key_reused",
            )
        return JSONResponse(
            record.response_body,
            status_code=record.status_code or 200,
            headers={REPLAYED_HEADER: "true"},
        )
