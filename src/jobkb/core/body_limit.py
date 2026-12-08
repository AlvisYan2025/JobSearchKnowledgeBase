"""Reject request bodies that are too large, before they are buffered or parsed.

Without this, a multipart upload of any size would be spooled to disk by the form
parser before a route ever got the chance to refuse it.
"""

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from jobkb.core.errors import problem_response


class MaxBodySizeMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    def _detail(self) -> str:
        return f"The request body is larger than the {self.max_bytes} byte limit."

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Fast path: an honest client declares the size up front.
        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            response = problem_response(
                status=413,
                code="payload_too_large",
                detail=self._detail(),
                instance=scope["path"],
                extensions={"max_bytes": self.max_bytes},
            )
            await response(scope, receive, send)
            return

        # Chunked or mis-declared bodies are counted as they arrive.
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise HTTPException(status_code=413, detail=self._detail())
            return message

        await self.app(scope, limited_receive, send)
