import uuid

from httpx import AsyncClient

from jobkb.core.db import Database
from jobkb.core.security import hash_api_key
from jobkb.modules.identity.models import ApiKey
from tests.integration.conftest import Actor, ActorFactory


async def test_created_key_works_and_is_limited_to_its_scopes(
    client: AsyncClient, owner: Actor
) -> None:
    response = await client.post(
        "/v1/api-keys",
        headers=owner.headers,
        json={"name": "resume-agent", "scopes": ["read"], "expires_in_days": 30},
    )

    assert response.status_code == 201
    created = response.json()
    assert created["name"] == "resume-agent"
    assert created["scopes"] == ["read"]
    assert created["expires_at"] is not None
    assert created["key"].startswith(f"jkb_{created['prefix']}_")

    agent_headers = {"Authorization": f"Bearer {created['key']}"}
    me = await client.get("/v1/me", headers=agent_headers)
    assert me.status_code == 200
    assert me.json()["scopes"] == ["read"]
    assert me.json()["user"]["id"] == str(owner.user.id)

    # A read-only key cannot mint further keys.
    escalation = await client.post(
        "/v1/api-keys", headers=agent_headers, json={"name": "x", "scopes": ["admin"]}
    )
    assert escalation.status_code == 403


async def test_secret_is_stored_only_as_a_hash(
    client: AsyncClient, owner: Actor, database: Database
) -> None:
    response = await client.post(
        "/v1/api-keys", headers=owner.headers, json={"name": "agent", "scopes": ["read"]}
    )
    created = response.json()

    async with database.session() as session:
        stored = await session.get_one(ApiKey, uuid.UUID(created["id"]))

    assert stored.key_hash == hash_api_key(created["key"])
    assert created["key"] not in (stored.key_hash, stored.prefix, stored.name)


async def test_listing_never_reveals_secrets(client: AsyncClient, owner: Actor) -> None:
    created = (
        await client.post(
            "/v1/api-keys", headers=owner.headers, json={"name": "agent", "scopes": ["read"]}
        )
    ).json()

    response = await client.get("/v1/api-keys", headers=owner.headers)

    assert response.status_code == 200
    listed = response.json()
    assert [key["name"] for key in listed] == ["test-key", "agent"]
    assert all("key" not in key and "key_hash" not in key for key in listed)
    assert created["key"] not in response.text


async def test_revoking_a_key_takes_effect_immediately(client: AsyncClient, owner: Actor) -> None:
    created = (
        await client.post(
            "/v1/api-keys", headers=owner.headers, json={"name": "agent", "scopes": ["read"]}
        )
    ).json()
    agent_headers = {"Authorization": f"Bearer {created['key']}"}
    assert (await client.get("/v1/me", headers=agent_headers)).status_code == 200

    revoke = await client.delete(f"/v1/api-keys/{created['id']}", headers=owner.headers)
    assert revoke.status_code == 204

    assert (await client.get("/v1/me", headers=agent_headers)).status_code == 401
    # Revoking again is harmless.
    again = await client.delete(f"/v1/api-keys/{created['id']}", headers=owner.headers)
    assert again.status_code == 204


async def test_users_cannot_see_or_revoke_each_others_keys(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    other = await make_actor()

    listed = await client.get("/v1/api-keys", headers=other.headers)
    assert [key["id"] for key in listed.json()] == [str(other.api_key.id)]

    revoke = await client.delete(f"/v1/api-keys/{owner.api_key.id}", headers=other.headers)
    assert revoke.status_code == 404
    assert (await client.get("/v1/me", headers=owner.headers)).status_code == 200


async def test_invalid_payload_is_reported_per_field(client: AsyncClient, owner: Actor) -> None:
    response = await client.post(
        "/v1/api-keys", headers=owner.headers, json={"name": "", "scopes": ["superuser"]}
    )

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "validation_error"
    assert {error["field"] for error in body["errors"]} == {"body.name", "body.scopes.0"}
