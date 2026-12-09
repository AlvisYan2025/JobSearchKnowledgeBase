"""MCP over stdio: for an agent that launches this program itself, on the user's machine.

The process talks to the database directly and acts as the one API key it was given
(``JOBKB_API_KEY``), with that key's scopes. stdout carries the protocol, so all
logging goes to stderr.
"""

import logging
import sys

from jobkb.adapters.blob import build_blob_store
from jobkb.config import Settings
from jobkb.core.db import Database
from jobkb.core.errors import AppError
from jobkb.core.logging import configure_logging
from jobkb.mcp_server.runtime import McpRuntime, describe_error, principal_from_api_key
from jobkb.mcp_server.server import build_mcp_server
from jobkb.modules.identity.service import IdentityService

logger = logging.getLogger(__name__)


async def run_stdio(settings: Settings) -> int:
    configure_logging(settings.log_level, settings.log_format, stream=sys.stderr)
    raw_key = settings.api_key.get_secret_value().strip() if settings.api_key else ""
    if not raw_key:
        sys.stderr.write("Set JOBKB_API_KEY to the API key the agent should act as.\n")
        return 2

    database = Database(settings.sqlalchemy_url, pool_size=2, max_overflow=0)
    blob_store = build_blob_store(settings)
    try:
        # Check the key once up front, so a wrong one fails loudly at start-up rather
        # than on the agent's first tool call.
        try:
            async with database.session() as session:
                await IdentityService(session).authenticate(raw_key)
        except AppError as exc:
            sys.stderr.write(f"JOBKB_API_KEY was not accepted: {describe_error(exc)}\n")
            return 1

        server = build_mcp_server(
            McpRuntime(
                settings=settings,
                database=database,
                blob_store=blob_store,
                resolve_principal=principal_from_api_key(raw_key),
            )
        )
        logger.info("serving MCP over stdio")
        await server.run_stdio_async()
        return 0
    finally:
        await blob_store.close()
        await database.dispose()
