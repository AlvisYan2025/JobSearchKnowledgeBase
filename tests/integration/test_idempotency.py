import asyncio
import json
from datetime import timedelta

import pytest
from pydantic import BaseModel
from sqlalchemy import func, select

from jobkb.core.db import Database
from jobkb.core.errors import UnprocessableError
from jobkb.core.idempotency import REPLAYED_HEADER, Idempotency, IdempotencyRecord
from jobkb.modules.audit.models import AuditEvent
from jobkb.modules.audit.service import AuditLog
from tests.integration.conftest import Actor, ActorFactory


class Receipt(BaseModel):
    number: int


class Work:
    """Stands in for a write: counts how often it ran and leaves a row behind."""

    def __init__(self, database: Database, actor: Actor) -> None:
        self.database = database
        self.actor = actor
        self.runs = 0

    async def submit(
        self,
        key: str | None,
        payload: dict[str, object],
        *,
        path: str = "/v1/things",
        ttl: timedelta = timedelta(hours=24),
        fail: bool = False,
        delay: float = 0.0,
    ) -> tuple[int, dict[str, object], bool]:
        async with self.database.session() as session:
            idempotency = Idempotency(
                session, user_id=self.actor.user.id, key=key, method="POST", path=path, ttl=ttl
            )

            async def action() -> Receipt:
                self.runs += 1
                AuditLog.for_principal(session, self.actor.principal).record(
                    "thing.create", "thing"
                )
                await asyncio.sleep(delay)
                if fail:
                    raise RuntimeError("write failed")
                return Receipt(number=self.runs)

            response = await idempotency.run(payload=payload, status_code=201, action=action)
        return (
            response.status_code,
            json.loads(bytes(response.body)),
            response.headers.get(REPLAYED_HEADER) == "true",
        )

    async def rows_written(self) -> int:
        async with self.database.session() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.action == "thing.create")
            )
        return count or 0


@pytest.fixture
def work(database: Database, owner: Actor) -> Work:
    return Work(database, owner)


async def test_without_a_key_every_request_does_the_work(work: Work) -> None:
    first = await work.submit(None, {"a": 1})
    second = await work.submit(None, {"a": 1})

    assert first == (201, {"number": 1}, False)
    assert second == (201, {"number": 2}, False)
    assert await work.rows_written() == 2


async def test_repeat_with_same_key_replays_the_original_response(work: Work) -> None:
    first = await work.submit("key-1", {"a": 1})
    second = await work.submit("key-1", {"a": 1})

    assert first == (201, {"number": 1}, False)
    assert second == (201, {"number": 1}, True)
    assert work.runs == 1
    assert await work.rows_written() == 1


async def test_same_key_with_a_different_payload_is_refused(work: Work) -> None:
    await work.submit("key-1", {"a": 1})

    with pytest.raises(UnprocessableError) as raised:
        await work.submit("key-1", {"a": 2})

    assert raised.value.code == "idempotency_key_reused"
    assert work.runs == 1


async def test_same_key_on_a_different_endpoint_is_refused(work: Work) -> None:
    await work.submit("key-1", {"a": 1}, path="/v1/things")

    with pytest.raises(UnprocessableError):
        await work.submit("key-1", {"a": 1}, path="/v1/other-things")


async def test_a_failed_request_can_be_retried_with_the_same_key(work: Work) -> None:
    with pytest.raises(RuntimeError):
        await work.submit("key-1", {"a": 1}, fail=True)
    assert await work.rows_written() == 0  # the failed attempt left nothing behind

    retry = await work.submit("key-1", {"a": 1})

    assert retry == (201, {"number": 2}, False)
    assert await work.rows_written() == 1


async def test_concurrent_duplicates_do_the_work_once(work: Work) -> None:
    results = await asyncio.gather(
        work.submit("key-1", {"a": 1}, delay=0.3),
        work.submit("key-1", {"a": 1}, delay=0.3),
    )

    assert work.runs == 1
    assert await work.rows_written() == 1
    assert sorted(replayed for _, _, replayed in results) == [False, True]
    assert {json.dumps(body) for _, body, _ in results} == {'{"number": 1}'}


async def test_keys_are_scoped_to_the_user(
    database: Database, owner: Actor, make_actor: ActorFactory
) -> None:
    other = await make_actor()
    mine, theirs = Work(database, owner), Work(database, other)

    await mine.submit("shared-key", {"a": 1})
    result = await theirs.submit("shared-key", {"a": 999})

    assert result == (201, {"number": 1}, False)
    assert theirs.runs == 1


async def test_an_expired_key_can_be_used_again(work: Work, database: Database) -> None:
    await work.submit("key-1", {"a": 1})

    # With a zero lifetime the stored record is already expired on the next request.
    result = await work.submit("key-1", {"a": 2}, ttl=timedelta(0))

    assert result == (201, {"number": 2}, False)
    async with database.session() as session:
        stored = await session.scalar(select(func.count()).select_from(IdempotencyRecord))
    assert stored == 1
