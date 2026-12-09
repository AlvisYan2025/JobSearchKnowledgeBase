"""Serves the MCP endpoint from the API process, behind the same API keys.

The transport is stateless (every request stands alone) and answers in plain JSON, so
any number of API instances can sit behind a load balancer without sticky sessions.
"""

from mcp.server.mcpserver import MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.types import Receive, Scope, Send

from jobkb.config import Settings
from jobkb.core.db import Database
from jobkb.core.errors import AppError, UnauthorizedError, problem_response
from jobkb.mcp_server.runtime import PRINCIPAL_SCOPE_KEY
from jobkb.modules.identity.service import IdentityService

MCP_PATH = "/mcp"


def api_key_from_headers(headers: Headers) -> str | None:
    """The same two forms the REST API accepts: a Bearer token or ``X-API-Key``."""
    scheme, _, credentials = headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and credentials.strip():
        return credentials.strip()
    return headers.get("x-api-key") or None


class McpEndpoint:
    """ASGI app: authenticates the request, then hands it to the MCP transport.

    Nothing reaches the protocol layer without a valid key, so an unauthenticated
    client cannot even list the tools.
    """

    def __init__(self, session_manager: StreamableHTTPSessionManager, database: Database) -> None:
        self._session_manager = session_manager
        self._database = database

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            raw_key = api_key_from_headers(Headers(scope=scope))
            if raw_key is None:
                raise UnauthorizedError(
                    "Authentication is required. Send your API key as "
                    "'Authorization: Bearer <key>'.",
                    code="missing_api_key",
                )
            async with self._database.session() as session:
                principal = await IdentityService(session).authenticate(raw_key)
        except AppError as exc:
            response = problem_response(
                status=exc.status_code,
                code=exc.code,
                detail=exc.detail,
                instance=scope["path"],
                extensions=exc.extensions,
                headers=exc.headers,
            )
            await response(scope, receive, send)
            return

        # The tools read the caller from here (see runtime.principal_from_http_request).
        scope[PRINCIPAL_SCOPE_KEY] = principal
        await self._session_manager.handle_request(scope, receive, send)


def transport_security(settings: Settings) -> TransportSecuritySettings:
    """Host and Origin allow-lists, when configured.

    These checks protect servers that trust whoever can reach them. This endpoint
    trusts no one without an API key, which a web page in the user's browser does not
    have, so they are optional hardening rather than the line of defence.
    """
    if not (settings.mcp_allowed_hosts or settings.mcp_allowed_origins):
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.mcp_allowed_hosts,
        allowed_origins=settings.mcp_allowed_origins,
    )


def build_mcp_endpoint(server: MCPServer, database: Database, settings: Settings) -> McpEndpoint:
    """Create the server's HTTP transport. Its session manager must then be run for
    the lifetime of the application: ``async with server.session_manager.run()``."""
    # Called for its side effect of creating the session manager; the Starlette app it
    # returns is not used, because requests are routed here by the main application.
    server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=transport_security(settings),
    )
    return McpEndpoint(server.session_manager, database)
