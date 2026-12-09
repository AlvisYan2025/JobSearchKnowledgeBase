import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import BaseModel, ValidationError
from starlette.datastructures import Headers

from jobkb.config import Settings
from jobkb.core.errors import ConflictError, NotFoundError, UnauthorizedError
from jobkb.core.security import Principal, Scope
from jobkb.mcp_server.http import api_key_from_headers, transport_security
from jobkb.mcp_server.runtime import (
    PRINCIPAL_SCOPE_KEY,
    ToolContext,
    describe_error,
    describe_validation_error,
    principal_from_http_request,
)
from jobkb.mcp_server.server import _markdown_filename


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Authorization": "Bearer jkb_abc_secret"}, "jkb_abc_secret"),
        ({"authorization": "bearer jkb_abc_secret"}, "jkb_abc_secret"),
        ({"Authorization": "Bearer   jkb_abc_secret  "}, "jkb_abc_secret"),
        ({"X-API-Key": "jkb_abc_secret"}, "jkb_abc_secret"),
        # The Authorization header wins when both are sent, as in the REST API.
        ({"Authorization": "Bearer one", "X-API-Key": "two"}, "one"),
        ({"Authorization": "Basic dXNlcjpwYXNz"}, None),
        ({"Authorization": "Bearer "}, None),
        ({"Authorization": "jkb_abc_secret"}, None),
        ({"X-API-Key": ""}, None),
        ({}, None),
    ],
)
def test_api_key_from_headers(headers: dict[str, str], expected: str | None) -> None:
    assert api_key_from_headers(Headers(headers)) == expected


def _context(request: object) -> ToolContext:
    return cast(ToolContext, SimpleNamespace(request_context=SimpleNamespace(request=request)))


async def test_tools_take_the_caller_from_the_authenticated_request() -> None:
    principal = Principal(
        user_id=uuid.uuid4(), api_key_id=uuid.uuid4(), scopes=frozenset({Scope.READ})
    )
    request = SimpleNamespace(scope={PRINCIPAL_SCOPE_KEY: principal})

    assert await principal_from_http_request(_context(request), cast(Any, None)) is principal


@pytest.mark.parametrize(
    "request_object",
    [
        None,  # no HTTP request at all
        SimpleNamespace(scope={}),  # request that never passed authentication
        SimpleNamespace(scope={PRINCIPAL_SCOPE_KEY: "jkb_looks_like_a_key"}),  # wrong type
        SimpleNamespace(headers={"authorization": "Bearer jkb_abc_secret"}),  # headers alone
    ],
)
async def test_tools_refuse_to_run_without_an_authenticated_caller(
    request_object: object,
) -> None:
    with pytest.raises(UnauthorizedError):
        await principal_from_http_request(_context(request_object), cast(Any, None))


def test_errors_are_described_code_first() -> None:
    assert describe_error(NotFoundError("Fact a/b was not found.")) == (
        "not_found: Fact a/b was not found."
    )
    assert describe_error(NotFoundError()) == "not_found"
    described = describe_error(
        ConflictError(
            "Already there.",
            code="duplicate_application",
            extensions={"existing_application_id": "0193-abc"},
        )
    )
    assert described == (
        'duplicate_application: Already there. {"existing_application_id": "0193-abc"}'
    )


def test_validation_errors_name_the_fields_at_fault() -> None:
    class Example(BaseModel):
        company: str
        count: int

    with pytest.raises(ValidationError) as caught:
        Example.model_validate({"count": "many"})

    described = describe_validation_error(caught.value)
    assert described.startswith("validation_error: ")
    assert "company: Field required" in described
    assert "count: " in described
    # The rejected input is the user's data; it is not echoed back into logs or errors.
    assert "many" not in described


@pytest.mark.parametrize(
    ("title", "filename"),
    [
        ("Cover letter - Acme, Backend", "cover-letter-acme-backend.md"),
        ("  Résumé (final) v2  ", "r-sum-final-v2.md"),
        ("../../etc/passwd", "etc-passwd.md"),
        ("!!!", "document.md"),
        ("x" * 300, "x" * 80 + ".md"),
    ],
)
def test_markdown_filename_is_safe_and_short(title: str, filename: str) -> None:
    assert _markdown_filename(title) == filename


def test_host_checks_are_off_unless_configured() -> None:
    default = transport_security(Settings(_env_file=None))
    assert default.enable_dns_rebinding_protection is False

    configured = transport_security(
        Settings(
            _env_file=None,
            mcp_allowed_hosts=["kb.example.com"],
            mcp_allowed_origins=["https://app.example.com"],
        )
    )
    assert configured.enable_dns_rebinding_protection is True
    assert configured.allowed_hosts == ["kb.example.com"]
    assert configured.allowed_origins == ["https://app.example.com"]


def test_mcp_settings_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBKB_MCP_ENABLED", "false")
    monkeypatch.setenv("JOBKB_MCP_ALLOWED_HOSTS", '["kb.example.com", "kb.example.com:443"]')
    monkeypatch.setenv("JOBKB_API_KEY", "jkb_abc_secret")

    settings = Settings(_env_file=None)

    assert settings.mcp_enabled is False
    assert settings.mcp_allowed_hosts == ["kb.example.com", "kb.example.com:443"]
    assert settings.api_key is not None
    assert settings.api_key.get_secret_value() == "jkb_abc_secret"
    assert "jkb_abc_secret" not in repr(settings)
