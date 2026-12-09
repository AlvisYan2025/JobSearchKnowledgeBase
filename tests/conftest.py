"""Fixtures shared by every test tier."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from jobkb.config import Settings
from jobkb.main import create_app


@asynccontextmanager
async def running(application: FastAPI) -> AsyncIterator[FastAPI]:
    """Run the application's startup and shutdown the way a server does: in one task.

    A fixture's setup and teardown run in different tasks, but task groups opened
    during startup (the MCP transport has one) must be closed by the task that
    opened them.
    """
    started = asyncio.Event()
    stop = asyncio.Event()

    async def serve() -> None:
        async with application.router.lifespan_context(application):
            started.set()
            await stop.wait()

    server = asyncio.create_task(serve())
    waiter = asyncio.create_task(started.wait())
    await asyncio.wait({server, waiter}, return_when=asyncio.FIRST_COMPLETED)
    if server.done():  # startup failed: surface the reason
        waiter.cancel()
        await server
    try:
        yield application
    finally:
        stop.set()
        await server


@pytest.fixture
def settings() -> Settings:
    # _env_file=None keeps a developer's local .env from leaking into tests.
    return Settings(_env_file=None, env="test", log_format="console")


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    async with running(create_app(settings)) as application:
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http
