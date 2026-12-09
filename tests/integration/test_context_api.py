from httpx import AsyncClient

from jobkb.core.security import Scope
from tests.integration.conftest import Actor, ActorFactory
from tests.support.files import PDF_TYPE, make_pdf

RESUME_TEXT = "Jane Doe\nSenior Backend Engineer\nPython, Postgres, AWS"


async def seed(client: AsyncClient, actor: Actor) -> dict[str, str]:
    """A primary resume, a non-primary document, three facts and two applications."""
    resume = await client.post(
        "/v1/documents",
        headers=actor.headers,
        files={"file": ("resume.pdf", make_pdf(RESUME_TEXT), PDF_TYPE)},
        data={"kind": "resume", "title": "Main resume", "primary": "true", "tags": "backend"},
    )
    assert resume.status_code == 201, resume.text
    other = await client.post(
        "/v1/documents",
        headers=actor.headers,
        files={"file": ("old.pdf", make_pdf("An older resume"), PDF_TYPE)},
        data={"kind": "resume", "title": "Old resume"},
    )
    assert other.status_code == 201, other.text

    facts = await client.put(
        "/v1/facts",
        headers=actor.headers,
        json={
            "facts": [
                {"category": "contact", "key": "email", "value": "jane@example.com"},
                {
                    "category": "preferences",
                    "key": "salary",
                    "value": {"min": 150000, "currency": "USD"},
                    "description": "Base salary",
                },
                {"category": "identity", "key": "ssn", "value": "000-00-0000", "sensitive": True},
            ]
        },
    )
    assert facts.status_code == 200, facts.text

    ids = {"resume": resume.json()["id"]}
    for company, status in (("Acme Corp", "applied"), ("Globex", "saved")):
        application = await client.post(
            "/v1/applications",
            headers=actor.headers,
            json={"company": company, "role_title": "Backend Engineer", "status": status},
        )
        assert application.status_code == 201, application.text
        ids[company] = application.json()["id"]
    return ids


async def test_context_brings_everything_together(client: AsyncClient, owner: Actor) -> None:
    ids = await seed(client, owner)

    response = await client.get("/v1/context", headers=owner.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["email"] == owner.user.email
    assert body["scopes"] == ["admin", "read", "sensitive", "write"]

    # Only the primary document of each kind, with its text.
    assert [d["document_id"] for d in body["primary_documents"]] == [ids["resume"]]
    document = body["primary_documents"][0]
    assert document["kind"] == "resume"
    assert document["title"] == "Main resume"
    assert document["tags"] == ["backend"]
    assert document["extraction_status"] == "ok"
    assert "Senior Backend Engineer" in document["text"]
    assert document["char_count"] == len(document["text"])
    assert document["truncated"] is False

    assert body["facts"] == {
        "contact": {"email": {"value": "jane@example.com", "redacted": False, "description": None}},
        "identity": {"ssn": {"value": "000-00-0000", "redacted": False, "description": None}},
        "preferences": {
            "salary": {
                "value": {"min": 150000, "currency": "USD"},
                "redacted": False,
                "description": "Base salary",
            }
        },
    }

    applications = body["applications"]
    assert applications["stats"]["total"] == 2
    assert applications["stats"]["open"] == 2
    assert applications["stats"]["by_status"]["applied"] == 1
    assert applications["stats"]["by_status"]["saved"] == 1
    assert [a["company"] for a in applications["recent"]] == ["Globex", "Acme Corp"]
    assert "job_description" not in applications["recent"][0]


async def test_context_withholds_sensitive_values_without_the_scope(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await seed(client, owner)
    agent = await make_actor([Scope.READ], user=owner.user)

    body = (await client.get("/v1/context", headers=agent.headers)).json()

    assert body["scopes"] == ["read"]
    assert body["facts"]["identity"]["ssn"] == {
        "value": None,
        "redacted": True,
        "description": None,
    }
    assert body["facts"]["contact"]["email"]["value"] == "jane@example.com"
    assert "000-00-0000" not in str(body)


async def test_context_options_trim_the_response(client: AsyncClient, owner: Actor) -> None:
    await seed(client, owner)

    without_text = (
        await client.get(
            "/v1/context",
            headers=owner.headers,
            params={"include_document_text": "false", "recent_applications": 0},
        )
    ).json()
    document = without_text["primary_documents"][0]
    assert document["text"] is None
    assert document["char_count"] > 0
    assert document["truncated"] is False
    assert without_text["applications"]["recent"] == []
    assert without_text["applications"]["stats"]["total"] == 2

    truncated = (
        await client.get(
            "/v1/context",
            headers=owner.headers,
            params={"max_document_chars": 8, "recent_applications": 1},
        )
    ).json()
    document = truncated["primary_documents"][0]
    assert document["text"] == "Jane Doe"
    assert document["char_count"] > 8
    assert document["truncated"] is True
    assert [a["company"] for a in truncated["applications"]["recent"]] == ["Globex"]


async def test_context_of_a_new_user_is_empty_not_an_error(
    client: AsyncClient, owner: Actor
) -> None:
    body = (await client.get("/v1/context", headers=owner.headers)).json()

    assert body["primary_documents"] == []
    assert body["facts"] == {}
    assert body["applications"]["stats"]["total"] == 0
    assert body["applications"]["recent"] == []


async def test_context_is_per_user_and_needs_the_read_scope(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await seed(client, owner)
    other = await make_actor()
    writer = await make_actor([Scope.WRITE], user=owner.user)

    theirs = (await client.get("/v1/context", headers=other.headers)).json()
    assert theirs["user"]["email"] == other.user.email
    assert theirs["primary_documents"] == []
    assert theirs["facts"] == {}
    assert theirs["applications"]["stats"]["total"] == 0

    refused = await client.get("/v1/context", headers=writer.headers)
    assert refused.status_code == 403
    assert refused.json()["required_scopes"] == ["read"]

    unauthenticated = await client.get("/v1/context")
    assert unauthenticated.status_code == 401


async def test_context_parameters_are_validated(client: AsyncClient, owner: Actor) -> None:
    for params in ({"max_document_chars": 0}, {"recent_applications": 500}):
        response = await client.get("/v1/context", headers=owner.headers, params=params)
        assert response.status_code == 422, params


async def test_reading_the_context_is_audited(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await seed(client, owner)
    agent = await make_actor([Scope.READ], user=owner.user)
    await client.get("/v1/context", headers=agent.headers)

    events = (
        await client.get(
            "/v1/audit-events", headers=owner.headers, params={"resource_type": "context"}
        )
    ).json()["items"]

    assert len(events) == 1
    assert events[0]["action"] == "context.read"
    assert events[0]["api_key_id"] == str(agent.api_key.id)
    assert events[0]["detail"] == {"documents": 1, "document_text_included": True, "facts": 3}
