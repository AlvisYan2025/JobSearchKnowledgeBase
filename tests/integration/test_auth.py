from datetime import timedelta

from httpx import AsyncClient

from jobkb.core.db import Database, utcnow
from jobkb.core.security import Scope
from jobkb.modules.identity.models import ApiKey
from tests.integration.conftest import Actor, ActorFactory


async def test_request_without_a_key_is_rejected(client: AsyncClient) -> None:
    response = await client.get("/v1/me")

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["www-authenticate"] == "Bearer"
    body = response.json()
    assert body["code"] == "missing_api_key"
    assert body["status"] == 401
    assert body["title"] == "Unauthorized"
    assert body["instance"] == "/v1/me"
    assert body["request_id"] == response.headers["x-request-id"]


async def test_malformed_and_unknown_keys_are_rejected_identically(
    client: AsyncClient, owner: Actor
) -> None:
    wrong_secret = owner.raw_key[:-4] + "AAAA"
    candidates = ["not-a-key", "jkb_", "jkb_deadbeefcafe_wrong", wrong_secret]

    bodies = []
    for candidate in candidates:
        response = await client.get("/v1/me", headers={"Authorization": f"Bearer {candidate}"})
        assert response.status_code == 401
        bodies.append({k: v for k, v in response.json().items() if k != "request_id"})

    # Nothing in the response reveals whether the prefix exists.
    assert all(body == bodies[0] for body in bodies)
    assert bodies[0]["code"] == "invalid_api_key"


async def test_valid_key_identifies_user_and_scopes(client: AsyncClient, owner: Actor) -> None:
    response = await client.get("/v1/me", headers=owner.headers)

    assert response.status_code == 200
    body = response.json()
    assert body["user"]["id"] == str(owner.user.id)
    assert body["user"]["email"] == owner.user.email
    assert body["api_key"]["id"] == str(owner.api_key.id)
    assert body["scopes"] == ["admin", "read", "sensitive", "write"]
    assert "key_hash" not in response.text
    assert owner.raw_key not in response.text


async def test_x_api_key_header_is_accepted(client: AsyncClient, owner: Actor) -> None:
    response = await client.get("/v1/me", headers={"X-API-Key": owner.raw_key})

    assert response.status_code == 200


async def test_revoked_key_stops_working(
    client: AsyncClient, owner: Actor, database: Database
) -> None:
    async with database.session() as session:
        key = await session.get_one(ApiKey, owner.api_key.id)
        key.revoked_at = utcnow()

    response = await client.get("/v1/me", headers=owner.headers)

    assert response.status_code == 401
    assert response.json()["code"] == "api_key_revoked"


async def test_expired_key_stops_working(
    client: AsyncClient, owner: Actor, database: Database
) -> None:
    async with database.session() as session:
        key = await session.get_one(ApiKey, owner.api_key.id)
        key.expires_at = utcnow() - timedelta(seconds=1)

    response = await client.get("/v1/me", headers=owner.headers)

    assert response.status_code == 401
    assert response.json()["code"] == "api_key_expired"


async def test_missing_scope_is_forbidden_and_names_the_scope(
    client: AsyncClient, make_actor: ActorFactory
) -> None:
    reader = await make_actor([Scope.READ])

    response = await client.get("/v1/api-keys", headers=reader.headers)

    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "insufficient_scope"
    assert body["required_scopes"] == ["admin"]


async def test_using_a_key_records_when_it_was_last_used(
    client: AsyncClient, owner: Actor, database: Database
) -> None:
    assert owner.api_key.last_used_at is None

    await client.get("/v1/me", headers=owner.headers)

    async with database.session() as session:
        key = await session.get_one(ApiKey, owner.api_key.id)
    assert key.last_used_at is not None
    assert utcnow() - key.last_used_at < timedelta(seconds=30)
