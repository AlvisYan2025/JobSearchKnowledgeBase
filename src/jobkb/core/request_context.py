"""Request-scoped context: request IDs, access logging, last-resort error handling.

Implemented as plain ASGI middleware (not ``BaseHTTPMiddleware``) so it adds no task
hops and streams responses untouched.
"""

import logging
import re
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from jobkb.core.errors import problem_response
from jobkb.core.logging import request_id_var

logger = logging.getLogger("jobkb.access")

REQUEST_ID_HEADER = "X-Request-ID"

# A caller-supplied ID is echoed back and written to logs, so only accept safe ones.
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-]{1,128}$")
_PROBE_PATHS = frozenset({"/healthz", "/readyz"})


def _resolve_request_id(headers: Headers) -> str:
    supplied = headers.get(REQUEST_ID_HEADER)
    if supplied and _SAFE_REQUEST_ID.fullmatch(supplied):
        return supplied
    return uuid.uuid4().hex


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _resolve_request_id(Headers(scope=scope))
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception:
                logger.exception("unhandled error")
                if response_started:
                    raise  # headers already sent; nothing better can be done
                # Never leak internals: the traceback is in the logs under this request ID.
                response = problem_response(
                    status=500,
                    code="internal_error",
                    detail="An unexpected error occurred.",
                    instance=scope["path"],
                )
                await response(scope, receive, send_with_request_id)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            level = logging.DEBUG if scope["path"] in _PROBE_PATHS else logging.INFO
            logger.log(
                level,
                "%s %s -> %d",
                scope["method"],
                scope["path"],
                status_code,
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status_code,
                    "duration_ms": duration_ms,
                },
            )
            request_id_var.reset(token)
