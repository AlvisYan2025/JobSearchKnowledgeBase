import json
import logging
import re

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from jobkb.core.errors import NotFoundError, install_error_handlers
from jobkb.core.logging import request_id_var
from jobkb.core.request_context import RequestContextMiddleware


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)

    @app.get("/echo")
    async def echo() -> dict[str, str | None]:
        return {"request_id": request_id_var.get()}

    @app.get("/missing")
    async def missing() -> None:
        raise NotFoundError("Thing 42 was not found.", extensions={"thing_id": 42})

    @app.get("/crash")
    async def crash() -> None:
        raise RuntimeError("database password is hunter2")

    return app


@pytest.fixture
async def http() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test")


async def test_request_id_is_generated_and_visible_to_handlers(http: AsyncClient) -> None:
    response = await http.get("/echo")

    request_id = response.headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)
    assert response.json() == {"request_id": request_id}


async def test_caller_supplied_request_id_is_kept(http: AsyncClient) -> None:
    response = await http.get("/echo", headers={"X-Request-ID": "agent-run-7.step-3"})

    assert response.headers["x-request-id"] == "agent-run-7.step-3"


@pytest.mark.parametrize("unsafe", ["has space", "x" * 129, "new\\nline", '"quoted"', "a;b"])
async def test_unsafe_request_id_is_replaced(http: AsyncClient, unsafe: str) -> None:
    response = await http.get("/echo", headers={"X-Request-ID": unsafe})

    assert response.headers["x-request-id"] != unsafe
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-request-id"])


async def test_request_id_does_not_leak_between_requests(http: AsyncClient) -> None:
    first = await http.get("/echo", headers={"X-Request-ID": "first"})
    second = await http.get("/echo")

    assert first.json()["request_id"] == "first"
    assert second.json()["request_id"] != "first"
    assert request_id_var.get() is None


async def test_app_errors_become_problem_details(http: AsyncClient) -> None:
    response = await http.get("/missing", headers={"X-Request-ID": "req-1"})

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "Thing 42 was not found.",
        "instance": "/missing",
        "code": "not_found",
        "request_id": "req-1",
        "thing_id": 42,
    }


async def test_unknown_routes_and_methods_are_problem_details_too(http: AsyncClient) -> None:
    not_found = await http.get("/nope")
    wrong_method = await http.post("/echo")

    assert not_found.status_code == 404
    assert not_found.json()["code"] == "not_found"
    assert not_found.headers["content-type"] == "application/problem+json"
    assert wrong_method.status_code == 405
    assert wrong_method.json()["code"] == "method_not_allowed"


async def test_unhandled_errors_are_hidden_from_the_client_but_logged(
    http: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="jobkb.access"):
        response = await http.get("/crash", headers={"X-Request-ID": "req-crash"})

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["x-request-id"] == "req-crash"
    body = response.json()
    assert body["code"] == "internal_error"
    assert body["request_id"] == "req-crash"
    assert "hunter2" not in json.dumps(body)

    # The operator can still find the cause from the request ID.
    logged = [record for record in caplog.records if record.exc_info]
    assert len(logged) == 1
    assert "hunter2" in str(logged[0].exc_info[1])  # type: ignore[index]


async def test_access_log_records_method_path_status_and_duration(
    http: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="jobkb.access"):
        await http.get("/missing")

    record = next(r for r in caplog.records if r.name == "jobkb.access")
    assert record.getMessage() == "GET /missing -> 404"
    assert record.__dict__["status"] == 404
    assert record.__dict__["duration_ms"] >= 0
