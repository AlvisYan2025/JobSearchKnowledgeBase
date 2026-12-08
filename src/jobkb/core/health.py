"""Liveness and readiness endpoints.

``/healthz`` answers whether the process is up. ``/readyz`` answers whether it can
serve traffic, by running every check registered on ``app.state.readiness_checks``
(database, blob storage, ...). Load balancers should use ``/readyz``.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from jobkb import __version__

logger = logging.getLogger(__name__)

ReadinessCheck = Callable[[], Awaitable[None]]

_CHECK_TIMEOUT_SECONDS = 5.0

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    version: str


class ReadinessResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, Literal["ok", "failed"]]


@router.get("/healthz", summary="Liveness probe")
async def healthz() -> HealthResponse:
    return HealthResponse(version=__version__)


@router.get(
    "/readyz",
    summary="Readiness probe",
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def readyz(request: Request, response: Response) -> ReadinessResponse:
    checks: dict[str, ReadinessCheck] = request.app.state.readiness_checks
    results: dict[str, Literal["ok", "failed"]] = {}

    for name, check in checks.items():
        try:
            await asyncio.wait_for(check(), timeout=_CHECK_TIMEOUT_SECONDS)
            results[name] = "ok"
        except Exception:
            # Details go to the logs only; the probe response is unauthenticated.
            logger.exception("readiness check failed", extra={"check": name})
            results[name] = "failed"

    ready = all(result == "ok" for result in results.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ok" if ready else "unavailable", checks=results)
