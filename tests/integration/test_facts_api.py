import pytest
from httpx import AsyncClient

from jobkb.core.security import Scope
from tests.integration.conftest import Actor, ActorFactory


async def put(
    client: AsyncClient, actor: Actor, category: str, key: str, value: object, **extra: object
) -> dict[str, object]:
    response = await client.put(
        f"/v1/facts/{category}/{key}", headers=actor.headers, json={"value": value, **extra}
    )
    assert response.status_code in (200, 201), response.text
    body: dict[str, object] = response.json()
    return body


# --- create, read, replace, delete ----------------------------------------------


async def test_put_creates_then_replaces_a_fact(client: AsyncClient, owner: Actor) -> None:
    created = await client.put(
        "/v1/facts/contact/email",
        headers=owner.headers,
        json={"value": "jane@example.com", "description": "Use for all applications"},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["category"] == "contact"
    assert body["key"] == "email"
    assert body["value"] == "jane@example.com"
    assert body["sensitive"] is False
    assert body["redacted"] is False
    assert body["description"] == "Use for all applications"

    replaced = await client.put(
        "/v1/facts/contact/email", headers=owner.headers, json={"value": "jane.doe@example.com"}
    )
    assert replaced.status_code == 200
    assert replaced.json()["id"] == body["id"]
    assert replaced.json()["value"] == "jane.doe@example.com"
    # Fields that are not sent keep their value.
    assert replaced.json()["description"] == "Use for all applications"
    assert replaced.json()["updated_at"] > body["updated_at"]

    fetched = await client.get("/v1/facts/contact/email", headers=owner.headers)
    assert fetched.status_code == 200
    assert fetched.json()["value"] == "jane.doe@example.com"


@pytest.mark.parametrize(
    "value",
    [
        "US citizen",
        150000,
        12.5,
        True,
        None,
        ["Python", "Go", "SQL"],
        {"min": 150000, "max": 190000, "currency": "USD", "negotiable": True},
        [{"school": "State University", "degree": "BSc", "year": 2018}],
        "",
    ],
)
async def test_any_json_value_round_trips_unchanged(
    client: AsyncClient, owner: Actor, value: object
) -> None:
    await put(client, owner, "misc", "thing", value)

    fetched = await client.get("/v1/facts/misc/thing", headers=owner.headers)

    assert fetched.json()["value"] == value


async def test_delete_removes_the_fact(client: AsyncClient, owner: Actor) -> None:
    await put(client, owner, "contact", "phone", "+1 555 0100")

    deleted = await client.delete("/v1/facts/contact/phone", headers=owner.headers)
    assert deleted.status_code == 204

    assert (await client.get("/v1/facts/contact/phone", headers=owner.headers)).status_code == 404
    again = await client.delete("/v1/facts/contact/phone", headers=owner.headers)
    assert again.status_code == 404


async def test_unknown_fact_is_not_found(client: AsyncClient, owner: Actor) -> None:
    response = await client.get("/v1/facts/contact/fax", headers=owner.headers)

    assert response.status_code == 404
    assert response.json()["detail"] == "Fact contact/fax was not found."


@pytest.mark.parametrize(
    "path",
    ["/v1/facts/Contact/email", "/v1/facts/contact/e mail", "/v1/facts/-x/y", "/v1/facts/a/b.c"],
)
async def test_invalid_identifiers_are_rejected(
    client: AsyncClient, owner: Actor, path: str
) -> None:
    response = await client.put(path, headers=owner.headers, json={"value": 1})

    assert response.status_code == 422


async def test_value_is_required_and_unknown_fields_are_rejected(
    client: AsyncClient, owner: Actor
) -> None:
    missing = await client.put("/v1/facts/a/b", headers=owner.headers, json={"sensitive": False})
    unknown = await client.put(
        "/v1/facts/a/b", headers=owner.headers, json={"value": 1, "valeu": 2}
    )

    assert missing.status_code == 422
    assert unknown.status_code == 422


async def test_oversized_value_is_rejected_with_a_hint(client: AsyncClient, owner: Actor) -> None:
    response = await client.put(
        "/v1/facts/notes/essay", headers=owner.headers, json={"value": "x" * 70_000}
    )

    assert response.status_code == 422
    assert response.json()["code"] == "value_too_large"
    assert "document" in response.json()["detail"]


# --- listing --------------------------------------------------------------------


async def test_list_is_alphabetical_and_filters_by_category(
    client: AsyncClient, owner: Actor
) -> None:
    await put(client, owner, "work_authorization", "us_status", "citizen")
    await put(client, owner, "contact", "phone", "+1 555 0100")
    await put(client, owner, "contact", "email", "jane@example.com")
    await put(client, owner, "education", "degree", "BSc Computer Science")

    everything = await client.get("/v1/facts", headers=owner.headers)
    assert [(f["category"], f["key"]) for f in everything.json()["items"]] == [
        ("contact", "email"),
        ("contact", "phone"),
        ("education", "degree"),
        ("work_authorization", "us_status"),
    ]

    contact = await client.get("/v1/facts", headers=owner.headers, params={"category": "contact"})
    assert [f["key"] for f in contact.json()["items"]] == ["email", "phone"]

    empty = await client.get("/v1/facts", headers=owner.headers, params={"category": "hobbies"})
    assert empty.json() == {"items": [], "next_cursor": None}

    categories = await client.get("/v1/facts/categories", headers=owner.headers)
    assert categories.json() == [
        {"category": "contact", "count": 2},
        {"category": "education", "count": 1},
        {"category": "work_authorization", "count": 1},
    ]


async def test_list_paginates_in_alphabetical_order(client: AsyncClient, owner: Actor) -> None:
    keys = [("a", "x"), ("a", "y"), ("b", "x"), ("b", "y"), ("c", "x")]
    for category, key in reversed(keys):
        await put(client, owner, category, key, 1)

    seen: list[tuple[str, str]] = []
    cursor: str | None = None
    while True:
        params: dict[str, str | int] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = (await client.get("/v1/facts", headers=owner.headers, params=params)).json()
        seen += [(f["category"], f["key"]) for f in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert seen == keys


# --- bulk -----------------------------------------------------------------------


async def test_bulk_put_creates_and_updates_in_one_request(
    client: AsyncClient, owner: Actor
) -> None:
    await put(client, owner, "contact", "email", "old@example.com")

    response = await client.put(
        "/v1/facts",
        headers=owner.headers,
        json={
            "facts": [
                {"category": "contact", "key": "email", "value": "new@example.com"},
                {"category": "contact", "key": "city", "value": "New York"},
                {"category": "salary", "key": "expectation", "value": 180000, "sensitive": True},
            ]
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["created"], body["updated"]) == (2, 1)
    assert [f["key"] for f in body["facts"]] == ["email", "city", "expectation"]
    listing = await client.get("/v1/facts", headers=owner.headers)
    assert len(listing.json()["items"]) == 3


async def test_bulk_put_is_all_or_nothing(client: AsyncClient, owner: Actor) -> None:
    response = await client.put(
        "/v1/facts",
        headers=owner.headers,
        json={
            "facts": [
                {"category": "contact", "key": "city", "value": "New York"},
                {"category": "notes", "key": "essay", "value": "x" * 70_000},
            ]
        },
    )

    assert response.status_code == 422
    listing = await client.get("/v1/facts", headers=owner.headers)
    assert listing.json()["items"] == []


async def test_bulk_put_rejects_the_same_fact_twice(client: AsyncClient, owner: Actor) -> None:
    response = await client.put(
        "/v1/facts",
        headers=owner.headers,
        json={
            "facts": [
                {"category": "contact", "key": "city", "value": "New York"},
                {"category": "contact", "key": "city", "value": "Boston"},
            ]
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "duplicate_fact"


# --- sensitive facts --------------------------------------------------------------


async def test_sensitive_values_are_withheld_from_keys_without_the_scope(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await put(client, owner, "salary", "current", 165000, sensitive=True)
    await put(client, owner, "contact", "email", "jane@example.com")
    agent = await make_actor([Scope.READ, Scope.WRITE], user=owner.user)

    listing = await client.get("/v1/facts", headers=agent.headers)
    facts = {(f["category"], f["key"]): f for f in listing.json()["items"]}

    # The agent learns the fact exists, so it can ask the user, but not its value.
    assert facts[("salary", "current")]["value"] is None
    assert facts[("salary", "current")]["redacted"] is True
    assert facts[("salary", "current")]["sensitive"] is True
    assert facts[("contact", "email")]["value"] == "jane@example.com"
    assert facts[("contact", "email")]["redacted"] is False
    assert "165000" not in listing.text

    direct = await client.get("/v1/facts/salary/current", headers=agent.headers)
    assert direct.status_code == 403
    assert direct.json()["required_scopes"] == ["sensitive"]
    assert "165000" not in direct.text

    # The owner's key, which holds the scope, sees the value.
    full = await client.get("/v1/facts/salary/current", headers=owner.headers)
    assert full.json()["value"] == 165000
    assert full.json()["redacted"] is False


async def test_keys_without_the_scope_cannot_change_or_expose_sensitive_facts(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await put(client, owner, "salary", "current", 165000, sensitive=True)
    agent = await make_actor([Scope.READ, Scope.WRITE], user=owner.user)

    overwrite = await client.put(
        "/v1/facts/salary/current", headers=agent.headers, json={"value": 1}
    )
    unflag = await client.put(
        "/v1/facts/salary/current",
        headers=agent.headers,
        json={"value": 1, "sensitive": False},
    )
    delete = await client.delete("/v1/facts/salary/current", headers=agent.headers)
    create_sensitive = await client.put(
        "/v1/facts/ids/passport", headers=agent.headers, json={"value": "X1", "sensitive": True}
    )
    bulk = await client.put(
        "/v1/facts",
        headers=agent.headers,
        json={
            "facts": [
                {"category": "contact", "key": "city", "value": "New York"},
                {"category": "salary", "key": "current", "value": 1},
            ]
        },
    )

    for response in (overwrite, unflag, delete, create_sensitive, bulk):
        assert response.status_code == 403
        assert response.json()["required_scopes"] == ["sensitive"]

    unchanged = await client.get("/v1/facts/salary/current", headers=owner.headers)
    assert unchanged.json()["value"] == 165000
    assert unchanged.json()["sensitive"] is True
    # The refused bulk request saved nothing, including its harmless first fact.
    assert (await client.get("/v1/facts/contact/city", headers=owner.headers)).status_code == 404

    # Ordinary facts remain writable for the agent.
    allowed = await client.put(
        "/v1/facts/contact/city", headers=agent.headers, json={"value": "New York"}
    )
    assert allowed.status_code == 201


async def test_sensitivity_is_kept_when_a_replacement_does_not_mention_it(
    client: AsyncClient, owner: Actor
) -> None:
    await put(client, owner, "salary", "current", 165000, sensitive=True)

    await put(client, owner, "salary", "current", 170000)

    fact = (await client.get("/v1/facts/salary/current", headers=owner.headers)).json()
    assert fact["value"] == 170000
    assert fact["sensitive"] is True


# --- authorization and isolation ------------------------------------------------


async def test_read_only_key_cannot_write_and_write_only_key_cannot_read(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await put(client, owner, "contact", "email", "jane@example.com")
    reader = await make_actor([Scope.READ], user=owner.user)
    writer = await make_actor([Scope.WRITE], user=owner.user)

    assert (await client.get("/v1/facts", headers=reader.headers)).status_code == 200
    refused_write = await client.put(
        "/v1/facts/contact/email", headers=reader.headers, json={"value": "x"}
    )
    refused_delete = await client.delete("/v1/facts/contact/email", headers=reader.headers)
    assert refused_write.status_code == 403
    assert refused_delete.status_code == 403

    assert (await client.get("/v1/facts", headers=writer.headers)).status_code == 403
    assert (
        await client.put("/v1/facts/contact/phone", headers=writer.headers, json={"value": "1"})
    ).status_code == 201


async def test_facts_are_private_to_each_user(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await put(client, owner, "contact", "email", "owner@example.com")
    other = await make_actor()

    assert (await client.get("/v1/facts", headers=other.headers)).json()["items"] == []
    assert (await client.get("/v1/facts/contact/email", headers=other.headers)).status_code == 404
    assert (
        await client.delete("/v1/facts/contact/email", headers=other.headers)
    ).status_code == 404

    # The same (category, key) is an independent fact for the other user.
    await put(client, other, "contact", "email", "other@example.com")
    mine = await client.get("/v1/facts/contact/email", headers=owner.headers)
    assert mine.json()["value"] == "owner@example.com"


# --- audit ----------------------------------------------------------------------


async def test_fact_access_is_audited_without_recording_values(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await put(client, owner, "salary", "current", 165000, sensitive=True)
    agent = await make_actor([Scope.READ], user=owner.user)
    await client.get("/v1/facts", headers=agent.headers)
    await client.get("/v1/facts/salary/current", headers=owner.headers)

    response = await client.get(
        "/v1/audit-events", headers=owner.headers, params={"resource_type": "fact"}
    )
    events = response.json()["items"]

    assert [event["action"] for event in events] == ["fact.read", "fact.list", "fact.create"]
    listed = events[1]
    assert listed["api_key_id"] == str(agent.api_key.id)
    assert listed["detail"] == {
        "count": 1,
        "sensitive_count": 1,
        "sensitive_values_revealed": False,
    }
    assert events[0]["resource_id"] == "salary/current"
    assert "165000" not in response.text
