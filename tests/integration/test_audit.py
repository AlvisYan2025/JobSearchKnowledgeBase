from httpx import AsyncClient

from jobkb.core.db import Database
from jobkb.core.security import Scope
from jobkb.modules.audit.service import AuditLog
from tests.integration.conftest import Actor, ActorFactory


async def test_key_lifecycle_is_audited_with_the_acting_key_and_request(
    client: AsyncClient, owner: Actor
) -> None:
    created = await client.post(
        "/v1/api-keys",
        headers={**owner.headers, "X-Request-ID": "req-create-1"},
        json={"name": "agent", "scopes": ["read"]},
    )
    await client.delete(f"/v1/api-keys/{created.json()['id']}", headers=owner.headers)

    response = await client.get(
        "/v1/audit-events", headers=owner.headers, params={"resource_type": "api_key"}
    )

    assert response.status_code == 200
    events = response.json()["items"]
    # Newest first; the oldest is the fixture's own key, created outside any request.
    assert [event["action"] for event in events] == [
        "api_key.revoke",
        "api_key.create",
        "api_key.create",
    ]
    create_event = events[1]
    assert create_event["resource_id"] == created.json()["id"]
    assert create_event["api_key_id"] == str(owner.api_key.id)
    assert create_event["request_id"] == "req-create-1"
    assert create_event["detail"] == {"name": "agent", "scopes": ["read"]}
    assert created.json()["key"] not in response.text


async def test_a_failed_change_leaves_no_audit_event(
    client: AsyncClient, owner: Actor, database: Database
) -> None:
    class Boom(Exception):
        pass

    try:
        async with database.session() as session:
            AuditLog.for_principal(session, owner.principal).record("thing.change", "thing", "t-1")
            raise Boom
    except Boom:
        pass

    response = await client.get(
        "/v1/audit-events", headers=owner.headers, params={"action": "thing.change"}
    )
    assert response.json()["items"] == []


async def test_audit_log_requires_admin_scope(
    client: AsyncClient, make_actor: ActorFactory
) -> None:
    agent = await make_actor([Scope.READ, Scope.WRITE])

    response = await client.get("/v1/audit-events", headers=agent.headers)

    assert response.status_code == 403


async def test_audit_events_are_private_to_each_user(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    other = await make_actor()

    response = await client.get("/v1/audit-events", headers=other.headers)

    resource_ids = {event["resource_id"] for event in response.json()["items"]}
    assert str(other.user.id) in resource_ids
    assert str(owner.user.id) not in resource_ids
    assert str(owner.api_key.id) not in resource_ids


async def test_audit_events_paginate_without_gaps_or_repeats(
    client: AsyncClient, owner: Actor, database: Database
) -> None:
    async with database.session() as session:
        log = AuditLog.for_principal(session, owner.principal)
        for index in range(7):
            log.record("thing.read", "thing", f"t-{index}")

    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, str | int] = {"action": "thing.read", "limit": 3}
        if cursor:
            params["cursor"] = cursor
        body = (await client.get("/v1/audit-events", headers=owner.headers, params=params)).json()
        seen += [event["resource_id"] for event in body["items"]]
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert pages == 3
    assert seen == [f"t-{index}" for index in reversed(range(7))]


async def test_invalid_cursor_and_limit_are_rejected(client: AsyncClient, owner: Actor) -> None:
    bad_cursor = await client.get(
        "/v1/audit-events", headers=owner.headers, params={"cursor": "not-a-cursor"}
    )
    assert bad_cursor.status_code == 422
    assert bad_cursor.json()["code"] == "invalid_cursor"

    bad_limit = await client.get("/v1/audit-events", headers=owner.headers, params={"limit": 0})
    assert bad_limit.status_code == 422
    assert bad_limit.json()["code"] == "validation_error"
