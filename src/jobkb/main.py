"""Application factory.

Run with ``uvicorn jobkb.main:create_app --factory`` or ``jobkb serve``.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from starlette.routing import Route

from jobkb import __version__
from jobkb.adapters.blob import BlobStore, build_blob_store
from jobkb.adapters.blob.s3 import S3BlobStore
from jobkb.api import v1
from jobkb.config import Settings, get_settings
from jobkb.core import health
from jobkb.core.body_limit import MaxBodySizeMiddleware
from jobkb.core.db import Database
from jobkb.core.errors import install_error_handlers
from jobkb.core.logging import configure_logging
from jobkb.core.request_context import RequestContextMiddleware
from jobkb.mcp_server.http import MCP_PATH, build_mcp_endpoint
from jobkb.mcp_server.runtime import McpRuntime, principal_from_http_request
from jobkb.mcp_server.server import build_mcp_server
from jobkb.web.router import install_web

logger = logging.getLogger(__name__)

_DESCRIPTION = """
Stores a user's key documents, hard facts and job application history, and serves
them to agents.

**Authentication**: send an API key as `Authorization: Bearer jkb_...`.
**Errors**: RFC 9457 problem details; branch on the `code` field.
**Lists**: cursor-paginated; pass `next_cursor` back as `?cursor=`.
**Retries**: send an `Idempotency-Key` header on POST requests to make them safe to repeat.
**Agents**: `GET /v1/context` returns everything at once; the same data is available as
MCP tools at `/mcp` (streamable HTTP, same API keys).
**Dashboard**: `/app` is a read-only view of the signed-in user's own records.
"""

# Multipart framing and the other form fields ride along with the file itself.
_MULTIPART_OVERHEAD_BYTES = 1024 * 1024

_BUCKET_ATTEMPTS = 30
_BUCKET_RETRY_SECONDS = 1.0


async def _ensure_bucket(blob_store: S3BlobStore) -> None:
    """Create the local bucket, waiting out an object store that is still starting."""
    for attempt in range(1, _BUCKET_ATTEMPTS + 1):
        try:
            await blob_store.ensure_bucket()
            return
        except Exception:
            if attempt == _BUCKET_ATTEMPTS:
                raise
            logger.warning("object store not ready, retrying", extra={"attempt": attempt})
            await asyncio.sleep(_BUCKET_RETRY_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    database: Database = app.state.db
    blob_store: BlobStore = app.state.blob_store
    logger.info(
        "starting",
        extra={"env": settings.env, "version": __version__, "blob_backend": settings.blob_backend},
    )
    if settings.s3_auto_create_bucket and isinstance(blob_store, S3BlobStore):
        await _ensure_bucket(blob_store)
    mcp_server: MCPServer | None = app.state.mcp_server
    try:
        if mcp_server is None:
            yield
        else:
            # Runs the task group the MCP transport handles its requests in.
            async with mcp_server.session_manager.run():
                yield
    finally:
        await blob_store.close()
        await database.dispose()
        logger.info("stopped")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    app = FastAPI(
        title="Job Application Knowledge Base",
        summary="Personal knowledge base and tool layer for job applications.",
        description=_DESCRIPTION,
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.state.settings = settings

    # Creating the engine opens no connections; the pool fills on first use.
    database = Database(
        settings.sqlalchemy_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        echo=settings.db_echo,
    )
    blob_store = build_blob_store(settings)
    app.state.db = database
    app.state.blob_store = blob_store
    app.state.readiness_checks = {"database": database.ping, "blob_store": blob_store.check}

    # Middleware added last runs first: the request context wraps everything, so
    # even a rejected oversized request gets a request ID and an access log line.
    app.add_middleware(
        MaxBodySizeMiddleware, max_bytes=settings.max_upload_bytes + _MULTIPART_OVERHEAD_BYTES
    )
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)

    app.include_router(health.router)
    app.include_router(v1.router)
    install_web(app)

    app.state.mcp_server = None
    if settings.mcp_enabled:
        mcp_server = build_mcp_server(
            McpRuntime(
                settings=settings,
                database=database,
                blob_store=blob_store,
                resolve_principal=principal_from_http_request,
            )
        )
        endpoint = build_mcp_endpoint(mcp_server, database, settings)
        # With and without a trailing slash, so no client is sent on a redirect.
        app.router.routes.append(Route(MCP_PATH, endpoint=endpoint))
        app.router.routes.append(Route(f"{MCP_PATH}/", endpoint=endpoint))
        app.state.mcp_server = mcp_server
    return app
