"""Application factory.

Run with ``uvicorn jobkb.main:create_app --factory`` or ``jobkb serve``.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from jobkb import __version__
from jobkb.api import v1
from jobkb.config import Settings, get_settings
from jobkb.core import health
from jobkb.core.db import Database
from jobkb.core.errors import install_error_handlers
from jobkb.core.logging import configure_logging
from jobkb.core.request_context import RequestContextMiddleware

logger = logging.getLogger(__name__)

_DESCRIPTION = """
Stores a user's key documents, hard facts and job application history, and serves
them to agents.

**Authentication**: send an API key as `Authorization: Bearer jkb_...`.
**Errors**: RFC 9457 problem details; branch on the `code` field.
**Lists**: cursor-paginated; pass `next_cursor` back as `?cursor=`.
**Retries**: send an `Idempotency-Key` header on POST requests to make them safe to repeat.
"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    database: Database = app.state.db
    logger.info("starting", extra={"env": settings.env, "version": __version__})
    try:
        yield
    finally:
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
    app.state.db = database
    app.state.readiness_checks = {"database": database.ping}

    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)

    app.include_router(health.router)
    app.include_router(v1.router)
    return app
