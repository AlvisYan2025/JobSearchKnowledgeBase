"""``jobkb mcp``: the real program, launched as a subprocess the way an agent would."""

import asyncio
import os
import sys

from httpx import AsyncClient
from mcp import Client, StdioServerParameters

from jobkb.config import Settings
from jobkb.core.db import Database
from jobkb.core.security import Scope
from jobkb.modules.identity.service import IdentityService
from tests.integration.conftest import Actor, ActorFactory
from tests.integration.test_context_api import seed

COMMAND = [sys.executable, "-m", "jobkb.cli", "mcp"]


def environment(settings: Settings, api_key: str | None) -> dict[str, str]:
    assert settings.database_url is not None
    env = {
        "PATH": os.environ["PATH"],
        "JOBKB_ENV": "test",
        "JOBKB_LOG_FORMAT": "console",
        "JOBKB_DATABASE_URL": settings.database_url.get_secret_value(),
        "JOBKB_BLOB_BACKEND": "filesystem",
        "JOBKB_BLOB_FS_ROOT": settings.blob_fs_root,
        # Whatever a developer's .env says, the test decides whether a key is set.
        "JOBKB_API_KEY": api_key or "",
    }
    return env


def server(settings: Settings, actor: Actor) -> StdioServerParameters:
    return StdioServerParameters(
        command=COMMAND[0], args=COMMAND[1:], env=environment(settings, actor.raw_key)
    )


async def run_to_exit(settings: Settings, api_key: str | None) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        *COMMAND,
        env=environment(settings, api_key),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
    assert process.returncode is not None
    return process.returncode, stdout.decode(), stderr.decode()


async def test_stdio_server_acts_as_the_configured_key(
    settings: Settings, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    await seed(client, owner)
    agent = await make_actor([Scope.READ, Scope.WRITE], user=owner.user)

    async with Client(server(settings, agent)) as mcp:
        tools = {tool.name for tool in (await mcp.list_tools()).tools}
        context = await mcp.call_tool("get_context", {})
        recorded = await mcp.call_tool(
            "record_application", {"company": "Initech", "role_title": "Platform Engineer"}
        )
        refused = await mcp.call_tool("get_fact", {"category": "identity", "key": "ssn"})

    assert {"get_context", "record_application", "set_fact"} <= tools
    assert not context.is_error, context.content
    assert context.structured_content is not None
    assert context.structured_content["user"]["email"] == owner.user.email
    assert context.structured_content["scopes"] == ["read", "write"]
    assert context.structured_content["facts"]["identity"]["ssn"]["redacted"] is True
    assert "Senior Backend Engineer" in context.structured_content["primary_documents"][0]["text"]
    assert not recorded.is_error, recorded.content
    assert refused.is_error
    assert "insufficient_scope" in refused.content[0].text  # type: ignore[union-attr]

    # Written by the subprocess, visible through the API, attributed to the agent's key.
    listing = await client.get(
        "/v1/applications", headers=owner.headers, params={"company": "initech"}
    )
    assert [item["role_title"] for item in listing.json()["items"]] == ["Platform Engineer"]
    events = (
        await client.get(
            "/v1/audit-events", headers=owner.headers, params={"action": "application.create"}
        )
    ).json()["items"]
    assert str(agent.api_key.id) in {event["api_key_id"] for event in events}


async def test_stdio_server_stops_working_when_its_key_is_revoked(
    settings: Settings, owner: Actor, make_actor: ActorFactory, database: Database
) -> None:
    agent = await make_actor([Scope.READ], user=owner.user)

    async with Client(server(settings, agent)) as mcp:
        before = await mcp.call_tool("get_context", {})
        async with database.session() as session:
            await IdentityService(session).revoke_api_key(owner.principal, agent.api_key.id)
        after = await mcp.call_tool("get_context", {})

    assert not before.is_error
    assert after.is_error
    assert "api_key_revoked" in after.content[0].text  # type: ignore[union-attr]


async def test_stdio_server_refuses_to_start_without_a_usable_key(
    settings: Settings, owner: Actor
) -> None:
    code, stdout, stderr = await run_to_exit(settings, None)
    assert code == 2
    assert "JOBKB_API_KEY" in stderr
    assert stdout == ""

    code, stdout, stderr = await run_to_exit(settings, "jkb_000000000000_wrong")
    assert code == 1
    assert "invalid_api_key" in stderr
    assert stdout == ""
