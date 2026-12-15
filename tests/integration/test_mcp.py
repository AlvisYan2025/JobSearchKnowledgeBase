"""The MCP server, driven through the SDK's own client over the real HTTP transport."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from fastapi import FastAPI
from httpx import AsyncClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from jobkb.config import Settings
from jobkb.core.db import Database
from jobkb.core.security import Scope
from jobkb.main import create_app
from jobkb.modules.identity.service import IdentityService
from tests.conftest import running
from tests.integration.conftest import Actor, ActorFactory
from tests.integration.test_context_api import seed

MCP_URL = "http://test/mcp"

EXPECTED_TOOLS = {
    "get_context",
    "list_facts",
    "get_fact",
    "set_fact",
    "list_documents",
    "get_document_text",
    "get_document_download_url",
    "save_text_document",
    "search_applications",
    "get_application",
    "record_application",
    "update_application",
    "add_application_event",
    "attach_document",
    "set_application_assessment",
    "get_interview_profile",
    "set_interview_readiness",
    "set_interview_area",
}
READ_ONLY_TOOLS = {
    "get_context",
    "list_facts",
    "get_fact",
    "list_documents",
    "get_document_text",
    "get_document_download_url",
    "search_applications",
    "get_application",
    "get_interview_profile",
}


@asynccontextmanager
async def connect(app: FastAPI, actor: Actor, *, mode: str = "auto") -> AsyncIterator[Client]:
    async with (
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers=actor.headers) as http,
        Client(streamable_http_client(MCP_URL, http_client=http), mode=mode) as client,
    ):
        yield client


async def call(client: Client, tool: str, **arguments: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content
    assert result.structured_content is not None
    # The text is what most agents read: it must carry the same data.
    assert json.loads(result.content[0].text) == result.structured_content  # type: ignore[union-attr]
    structured: dict[str, Any] = result.structured_content
    return structured


async def call_error(client: Client, tool: str, **arguments: Any) -> str:
    result = await client.call_tool(tool, arguments)
    assert result.is_error, result.content
    text: str = result.content[0].text  # type: ignore[union-attr]
    return text


# --- access to the endpoint -----------------------------------------------------


async def test_endpoint_requires_a_valid_api_key(
    client: AsyncClient, owner: Actor, database: Database
) -> None:
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    missing = await client.post("/mcp", json=request)
    assert missing.status_code == 401
    assert missing.json()["code"] == "missing_api_key"
    assert missing.headers["www-authenticate"] == "Bearer"
    assert missing.headers["x-request-id"]

    wrong = await client.post(
        "/mcp", json=request, headers={"Authorization": "Bearer jkb_000000000000_nope"}
    )
    assert wrong.status_code == 401
    assert wrong.json()["code"] == "invalid_api_key"

    async with database.session() as session:
        await IdentityService(session).revoke_api_key(owner.principal, owner.api_key.id)
    revoked = await client.post("/mcp", json=request, headers=owner.headers)
    assert revoked.status_code == 401
    assert revoked.json()["code"] == "api_key_revoked"

    # No tool names leak to a caller without a key, on either spelling of the path.
    for response in (missing, wrong, revoked, await client.post("/mcp/", json=request)):
        assert "get_context" not in response.text


async def test_endpoint_accepts_the_x_api_key_header(app: FastAPI, owner: Actor) -> None:
    async with (
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), headers={"X-API-Key": owner.raw_key}
        ) as http,
        Client(streamable_http_client(MCP_URL, http_client=http)) as client,
    ):
        context = await call(client, "get_context")

    assert context["user"]["email"] == owner.user.email


async def test_both_protocol_generations_are_served(
    app: FastAPI, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    """Newer clients discover the server directly; older ones open with an
    `initialize` handshake. Authentication and isolation must hold for both."""
    await seed(client, owner)
    other = await make_actor()
    versions = {}

    for mode in ("auto", "legacy"):
        async with connect(app, owner, mode=mode) as mcp:
            versions[mode] = mcp.session.protocol_version
            assert len((await mcp.list_tools()).tools) == len(EXPECTED_TOOLS)
            mine = await call(mcp, "get_context")
            recorded = await call(
                mcp, "record_application", company=f"Via {mode}", role_title="Engineer"
            )
        async with connect(app, other, mode=mode) as mcp:
            theirs = await call(mcp, "get_context")
            hidden = await call_error(mcp, "get_application", application_id=recorded["id"])

        assert mine["user"]["email"] == owner.user.email, mode
        assert mine["facts"]["contact"]["email"]["value"] == "jane@example.com", mode
        assert theirs["user"]["email"] == other.user.email, mode
        assert theirs["facts"] == {}, mode
        assert "not_found" in hidden, mode

    # The two connections really did speak different protocol versions.
    assert versions["auto"] != versions["legacy"]


async def test_endpoint_can_be_switched_off(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"mcp_enabled": False}))
    async with (
        running(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as http,
    ):
        response = await http.post(MCP_URL, json={})
        health = await http.get("http://test/healthz")

    assert response.status_code == 404
    assert health.status_code == 200


async def test_host_allow_list_is_enforced_when_configured(
    settings: Settings, owner: Actor
) -> None:
    app = create_app(settings.model_copy(update={"mcp_allowed_hosts": ["kb.example.com"]}))
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {**owner.headers, "Accept": "application/json, text/event-stream"}
    async with (
        running(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers=headers) as http,
    ):
        refused = await http.post("http://evil.example.net/mcp", json=request)
        allowed = await http.post("http://kb.example.com/mcp", json=request)

    assert refused.status_code == 421
    assert allowed.status_code == 200, allowed.text


# --- the tools ------------------------------------------------------------------


async def test_tools_are_listed_with_instructions_and_no_way_to_delete(
    app: FastAPI, owner: Actor
) -> None:
    async with connect(app, owner) as client:
        tools = (await client.list_tools()).tools

    by_name = {tool.name: tool for tool in tools}
    assert set(by_name) == EXPECTED_TOOLS
    assert not [name for name in by_name if "delete" in name or "remove" in name]
    for name, tool in by_name.items():
        assert tool.description, name
        assert tool.annotations is not None, name
        assert tool.annotations.read_only_hint is (name in READ_ONLY_TOOLS), name
        if name not in READ_ONLY_TOOLS:
            assert tool.annotations.destructive_hint is False, name
    # Agents are told which statuses exist rather than left to guess.
    schema = json.dumps(by_name["record_application"].input_schema)
    assert '"saved"' in schema
    assert '"withdrawn"' in schema


async def test_get_context_matches_the_rest_endpoint(
    app: FastAPI, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await seed(client, owner)
    agent = await make_actor([Scope.READ], user=owner.user)

    async with connect(app, agent) as mcp:
        context = await call(mcp, "get_context")
        light = await call(mcp, "get_context", include_document_text=False, recent_applications=1)
    rest = (await client.get("/v1/context", headers=agent.headers)).json()

    context.pop("generated_at")
    rest.pop("generated_at")
    assert context == rest
    assert context["scopes"] == ["read"]
    assert context["facts"]["identity"]["ssn"] == {
        "value": None,
        "redacted": True,
        "description": None,
    }
    assert "Senior Backend Engineer" in context["primary_documents"][0]["text"]
    assert light["primary_documents"][0]["text"] is None
    assert len(light["applications"]["recent"]) == 1


async def test_an_agent_can_run_a_whole_application_through_the_tools(
    app: FastAPI, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    ids = await seed(client, owner)
    agent = await make_actor([Scope.READ, Scope.WRITE], user=owner.user)

    async with connect(app, agent) as mcp:
        # Learn something from the user and remember it.
        saved = await call(
            mcp,
            "set_fact",
            category="preferences",
            key="notice_period",
            value={"weeks": 4},
            description="Current employer's notice period",
        )
        assert saved["created"] is True
        fact = await call(mcp, "get_fact", category="preferences", key="notice_period")
        assert fact["value"] == {"weeks": 4}
        listed = await call(mcp, "list_facts", category="preferences")
        assert {f["key"] for f in listed["facts"]} == {"salary", "notice_period"}

        # Check for an earlier application, then read the resume.
        earlier = await call(mcp, "search_applications", company="initech")
        assert earlier["items"] == []
        documents = await call(mcp, "list_documents", kind="resume")
        assert [d["id"] for d in documents["items"] if d["is_primary"]] == [ids["resume"]]
        resume = await call(mcp, "get_document_text", document_id=ids["resume"], max_chars=8)
        assert resume["text"] == "Jane Doe"
        assert resume["truncated"] is True

        # Write a cover letter, apply, and record what was sent.
        letter = await call(
            mcp,
            "save_text_document",
            kind="cover_letter",
            title="Cover letter - Initech, Platform Engineer",
            content="Dear Initech team,\n\nI would like to apply.",
            tags=["initech"],
        )
        assert letter["kind"] == "cover_letter"
        assert letter["latest_version"]["filename"] == "cover-letter-initech-platform-engineer.md"
        application = await call(
            mcp,
            "record_application",
            company="Initech",
            role_title="Platform Engineer",
            posting_url="https://jobs.example.com/initech/42",
            job_description="Run our platform.",
            work_mode="remote",
            applied_at="2026-12-01",
            extra={"salary_range": "150-180k"},
            documents=[{"document_id": ids["resume"]}, {"document_id": letter["id"]}],
        )
        application_id = application["id"]
        assert application["status"] == "applied"
        assert application["applied_at"] == "2026-12-01T00:00:00Z"
        assert {d["kind"] for d in application["documents"]} == {"resume", "cover_letter"}

        # The cover letter is revised and the newer version attached instead.
        revised = await call(
            mcp,
            "save_text_document",
            document_id=letter["id"],
            content="Dear Initech team,\n\nI am excited to apply.",
            notes="Warmer opening",
        )
        assert revised["latest_version"]["version_number"] == 2
        attached = await call(
            mcp, "attach_document", application_id=application_id, document_id=letter["id"]
        )
        versions = {d["kind"]: d["version_number"] for d in attached["documents"]}
        assert versions == {"resume": 1, "cover_letter": 2}

        # Things happen.
        await call(
            mcp,
            "add_application_event",
            application_id=application_id,
            type="status_change",
            status="screening",
        )
        await call(
            mcp,
            "add_application_event",
            application_id=application_id,
            type="interview",
            title="Technical phone screen",
            occurred_at="2026-12-15T15:00:00Z",
            data={"interviewer": "Sam Lee"},
        )
        await call(
            mcp,
            "update_application",
            application_id=application_id,
            changes={"notes": "Recruiter: Sam Lee", "location": "Remote (EU)"},
        )

        found = await call(mcp, "search_applications", open_only=True, query="platform")
        assert [a["id"] for a in found["items"]] == [application_id]
        final = await call(mcp, "get_application", application_id=application_id)

    assert final["status"] == "screening"
    assert final["notes"] == "Recruiter: Sam Lee"
    assert final["location"] == "Remote (EU)"
    assert final["job_description"] == "Run our platform."
    assert [e["type"] for e in final["events"]] == ["interview", "status_change", "status_change"]

    # The REST API sees exactly what the agent did.
    rest = (await client.get(f"/v1/applications/{application_id}", headers=owner.headers)).json()
    assert rest == final
    text = await client.get(f"/v1/documents/{letter['id']}/text", headers=owner.headers)
    assert "excited to apply" in text.json()["text"]


# --- failures -------------------------------------------------------------------


async def test_failures_are_reported_with_a_code_the_agent_can_act_on(
    app: FastAPI, client: AsyncClient, owner: Actor
) -> None:
    ids = await seed(client, owner)
    missing = str(uuid.uuid4())

    async with connect(app, owner) as mcp:
        not_found = await call_error(mcp, "get_application", application_id=missing)
        no_fact = await call_error(mcp, "get_fact", category="contact", key="fax")
        duplicate = await call_error(
            mcp, "record_application", company="acme corp", role_title="backend engineer"
        )
        invalid = await call_error(mcp, "record_application", company="  ", role_title="Engineer")
        bad_event = await call_error(
            mcp, "add_application_event", application_id=ids["Acme Corp"], type="note"
        )
        bad_patch = await call_error(
            mcp, "update_application", application_id=ids["Acme Corp"], changes={"status": "offer"}
        )
        no_link = await call_error(mcp, "get_document_download_url", document_id=ids["resume"])
        new_without_kind = await call_error(mcp, "save_text_document", content="Hello")
        malformed = await call_error(mcp, "get_application", application_id="not-a-uuid")

    assert "not_found" in not_found
    assert missing in not_found
    assert "not_found" in no_fact
    assert "duplicate_application" in duplicate
    assert ids["Acme Corp"] in duplicate  # tells the agent which application to use instead
    assert "validation_error" in invalid
    assert "company" in invalid
    assert "validation_error" in bad_event
    assert "validation_error" in bad_patch
    assert "status" in bad_patch
    assert "presigned_urls_unsupported" in no_link
    assert "'kind' and 'title' are required" in new_without_kind
    assert "application_id" in malformed


async def test_a_key_without_write_scope_cannot_change_anything(
    app: FastAPI, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    ids = await seed(client, owner)
    reader = await make_actor([Scope.READ], user=owner.user)

    async with connect(app, reader) as mcp:
        errors = [
            await call_error(mcp, "set_fact", category="contact", key="email", value="x@y.z"),
            await call_error(mcp, "save_text_document", kind="other", title="T", content="text"),
            await call_error(mcp, "record_application", company="X", role_title="Y"),
            await call_error(
                mcp,
                "add_application_event",
                application_id=ids["Acme Corp"],
                type="note",
                body="hi",
            ),
            await call_error(
                mcp, "update_application", application_id=ids["Acme Corp"], changes={"notes": "n"}
            ),
            await call_error(
                mcp, "attach_document", application_id=ids["Acme Corp"], document_id=ids["resume"]
            ),
        ]
        sensitive = await call_error(mcp, "get_fact", category="identity", key="ssn")
        redacted = await call(mcp, "list_facts", category="identity")

    for error in errors:
        assert "insufficient_scope" in error, error
        assert '"required_scopes": ["write"]' in error, error
    assert "insufficient_scope" in sensitive
    assert '"required_scopes": ["sensitive"]' in sensitive
    assert redacted["facts"][0]["redacted"] is True
    assert redacted["facts"][0]["value"] is None

    # Nothing changed.
    after = (await client.get("/v1/context", headers=owner.headers)).json()
    assert after["facts"]["contact"]["email"]["value"] == "jane@example.com"
    assert after["applications"]["stats"]["total"] == 2
    acme = (await client.get(f"/v1/applications/{ids['Acme Corp']}", headers=owner.headers)).json()
    assert acme["notes"] is None
    assert len(acme["events"]) == 1
    assert acme["documents"] == []
    documents = (await client.get("/v1/documents", headers=owner.headers)).json()["items"]
    assert len(documents) == 2


async def test_a_failed_tool_call_leaves_nothing_behind(
    app: FastAPI, client: AsyncClient, owner: Actor
) -> None:
    async with connect(app, owner) as mcp:
        error = await call_error(
            mcp,
            "record_application",
            company="Initech",
            role_title="Engineer",
            documents=[{"document_id": str(uuid.uuid4())}],
        )

    assert "unknown_document" in error
    listing = await client.get("/v1/applications", headers=owner.headers)
    assert listing.json()["items"] == []


async def test_tools_only_reach_the_callers_own_data(
    app: FastAPI, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    ids = await seed(client, owner)
    other = await make_actor()

    async with connect(app, other) as mcp:
        context = await call(mcp, "get_context")
        facts = await call(mcp, "list_facts")
        documents = await call(mcp, "list_documents", include_archived=True)
        applications = await call(mcp, "search_applications")
        errors = [
            await call_error(mcp, "get_application", application_id=ids["Acme Corp"]),
            await call_error(mcp, "get_document_text", document_id=ids["resume"]),
            await call_error(mcp, "get_fact", category="contact", key="email"),
            await call_error(
                mcp,
                "add_application_event",
                application_id=ids["Acme Corp"],
                type="note",
                body="mine now",
            ),
            await call_error(
                mcp, "update_application", application_id=ids["Acme Corp"], changes={"notes": "x"}
            ),
            await call_error(
                mcp, "save_text_document", document_id=ids["resume"], content="overwritten"
            ),
        ]
        # Their own application cannot borrow the owner's document.
        theirs = await call(mcp, "record_application", company="Acme Corp", role_title="Backend")
        stolen = await call_error(
            mcp, "attach_document", application_id=theirs["id"], document_id=ids["resume"]
        )

    assert context["user"]["email"] == other.user.email
    assert context["primary_documents"] == []
    assert context["facts"] == {}
    assert facts["facts"] == []
    assert documents["items"] == []
    assert applications["items"] == []
    for error in errors:
        assert "not_found" in error, error
    assert "unknown_document" in stolen

    acme = (await client.get(f"/v1/applications/{ids['Acme Corp']}", headers=owner.headers)).json()
    assert acme["notes"] is None
    assert len(acme["events"]) == 1
    versions = await client.get(f"/v1/documents/{ids['resume']}/versions", headers=owner.headers)
    assert len(versions.json()) == 1


async def test_concurrent_callers_never_see_each_others_identity(
    app: FastAPI, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await seed(client, owner)
    other = await make_actor()

    async def emails(actor: Actor) -> set[str]:
        async with connect(app, actor) as mcp:
            contexts = await asyncio.gather(*(call(mcp, "get_context") for _ in range(8)))
        return {context["user"]["email"] for context in contexts}

    mine, theirs = await asyncio.gather(emails(owner), emails(other))

    assert mine == {owner.user.email}
    assert theirs == {other.user.email}


async def test_tool_calls_are_audited_under_the_agents_key(
    app: FastAPI, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    ids = await seed(client, owner)
    agent = await make_actor([Scope.READ, Scope.WRITE], user=owner.user)

    async with connect(app, agent) as mcp:
        await call(mcp, "get_context")
        await call(mcp, "get_document_text", document_id=ids["resume"])
        await call(mcp, "set_fact", category="contact", key="phone", value="+1 555 0100")
        await call(mcp, "record_application", company="Initech", role_title="Engineer")

    events = (
        await client.get("/v1/audit-events", headers=owner.headers, params={"limit": 200})
    ).json()["items"]
    by_agent = [event for event in events if event["api_key_id"] == str(agent.api_key.id)]

    actions = {event["action"] for event in by_agent}
    assert {"context.read", "document.read_text", "fact.create", "application.create"} <= actions
    # Each event can be traced back to the HTTP request that caused it.
    assert all(event["request_id"] for event in by_agent)
