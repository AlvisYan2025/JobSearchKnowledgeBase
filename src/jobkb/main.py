"""Application factory.

Run with ``uvicorn jobkb.main:create_app --factory``.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from jobkb import __version__
from jobkb.config import Settings, get_settings
from jobkb.core import health
from jobkb.core.logging import configure_logging

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    logger.info("starting", extra={"env": settings.env, "version": __version__})
    yield
    logger.info("stopped")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    app = FastAPI(
        title="Job Application Knowledge Base",
        summary="Personal knowledge base and tool layer for job applications.",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.state.settings = settings
    app.state.readiness_checks = {}

    app.include_router(health.router)
    return app
