"""Smoke test against a stack that is already running: the local Docker stack, or a
deployed environment right after a release.

    JOBKB_E2E_BASE_URL=http://127.0.0.1:8000 JOBKB_E2E_API_KEY=jkb_... uv run pytest tests/e2e

The key needs the ``read`` and ``write`` scopes. The test walks the path an agent
takes (save a document, a fact and an application, then read them back over REST and
over MCP) using clearly named synthetic records, and removes them again afterwards.
It never touches existing data, and never marks anything as primary.
"""

import os
import uuid
from collections.abc import AsyncIterator

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

BASE_URL = os.environ.get("JOBKB_E2E_BASE_URL", "").rstrip("/")
API_KEY = os.environ.get("JOBKB_E2E_API_KEY", "")

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        not (BASE_URL and API_KEY),
        reason="set JOBKB_E2E_BASE_URL and JOBKB_E2E_API_KEY to run against a live stack",
    ),
]

CATEGORY = "e2e-smoke"
HEADERS = {"Authorization": f"Bearer {API_KEY}"}


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=BASE_URL, headers=HEADERS, timeout=30) as client:
        yield client


async def test_the_stack_is_up_and_the_key_works(api: httpx.AsyncClient) -> None:
    assert (await api.get("/healthz")).status_code == 200
    ready = await api.get("/readyz")
    assert ready.status_code == 200, ready.text

    me = await api.get("/v1/me")
    assert me.status_code == 200, me.text
    assert {"read", "write"} <= set(me.json()["scopes"])

    anonymous = await api.get("/v1/me", headers={"Authorization": ""})
    assert anonymous.status_code == 401


async def test_an_agents_round_trip(api: httpx.AsyncClient) -> None:
    marker = uuid.uuid4().hex[:12]
    text = f"Synthetic smoke-test document {marker}. Not real data."
    document_id = application_id = None
    fact_saved = False

    try:
        # --- write, over REST -----------------------------------------------------
        document = await api.post(
            "/v1/documents",
            files={"file": (f"smoke-{marker}.txt", text.encode(), "text/plain")},
            data={"kind": "other", "title": f"e2e smoke {marker}", "tags": "e2e-smoke"},
        )
        assert document.status_code == 201, document.text
        document_id = document.json()["id"]
        assert document.json()["is_primary"] is False

        fact = await api.put(f"/v1/facts/{CATEGORY}/{marker}", json={"value": {"marker": marker}})
        assert fact.status_code in (200, 201), fact.text
        fact_saved = True

        application = await api.post(
            "/v1/applications",
            headers={"Idempotency-Key": f"e2e-smoke-{marker}"},
            json={
                "company": f"E2E Smoke {marker}",
                "role_title": "Synthetic role",
                "status": "saved",
                "documents": [{"document_id": document_id}],
            },
        )
        assert application.status_code == 201, application.text
        application_id = application.json()["id"]

        # --- read back, over REST -------------------------------------------------
        stored = await api.get(f"/v1/documents/{document_id}/text")
        assert stored.status_code == 200, stored.text
        assert stored.json()["text"].strip() == text

        download = await api.get(f"/v1/documents/{document_id}/download")
        assert download.status_code == 200
        assert download.content == text.encode()

        context = await api.get("/v1/context")
        assert context.status_code == 200, context.text
        assert context.json()["facts"][CATEGORY][marker]["value"] == {"marker": marker}
        assert application_id in {item["id"] for item in context.json()["applications"]["recent"]}

        # --- read back, over MCP --------------------------------------------------
        async with (
            httpx2.AsyncClient(headers=HEADERS, timeout=30) as http,
            Client(streamable_http_client(f"{BASE_URL}/mcp", http_client=http)) as agent,
        ):
            tools = {tool.name for tool in (await agent.list_tools()).tools}
            assert {"get_context", "get_document_text", "record_application"} <= tools

            result = await agent.call_tool("get_fact", {"category": CATEGORY, "key": marker})
            assert not result.is_error, result.content
            assert result.structured_content is not None
            assert result.structured_content["value"] == {"marker": marker}

            result = await agent.call_tool("get_application", {"application_id": application_id})
            assert not result.is_error, result.content
            assert result.structured_content is not None
            linked = {item["document_id"] for item in result.structured_content["documents"]}
            assert linked == {document_id}
    finally:
        # Remove everything the test created, also when an assertion failed.
        if application_id is not None:
            await api.delete(f"/v1/applications/{application_id}")
        if fact_saved:
            await api.delete(f"/v1/facts/{CATEGORY}/{marker}")
        if document_id is not None:
            await api.delete(f"/v1/documents/{document_id}", params={"permanent": "true"})

    assert (await api.get(f"/v1/applications/{application_id}")).status_code == 404
    assert (await api.get(f"/v1/facts/{CATEGORY}/{marker}")).status_code == 404
    assert (await api.get(f"/v1/documents/{document_id}")).status_code == 404
