from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from jobkb.core.body_limit import MaxBodySizeMiddleware
from jobkb.core.errors import install_error_handlers
from jobkb.core.request_context import RequestContextMiddleware

LIMIT = 1000


@pytest.fixture
async def http() -> AsyncIterator[AsyncClient]:
    app = FastAPI()
    app.add_middleware(MaxBodySizeMiddleware, max_bytes=LIMIT)
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)

    @app.post("/echo-size")
    async def echo_size(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_body_at_the_limit_is_accepted(http: AsyncClient) -> None:
    response = await http.post("/echo-size", content=b"x" * LIMIT)

    assert response.status_code == 200
    assert response.json() == {"size": LIMIT}


async def test_declared_oversized_body_is_rejected_before_it_is_read(http: AsyncClient) -> None:
    response = await http.post("/echo-size", content=b"x" * (LIMIT + 1))

    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "payload_too_large"
    assert body["max_bytes"] == LIMIT
    assert body["request_id"] == response.headers["x-request-id"]


async def test_chunked_oversized_body_is_cut_off_while_streaming(http: AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(5):
            yield b"x" * 400  # no Content-Length is sent for a streamed body

    response = await http.post("/echo-size", content=chunks())

    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"
