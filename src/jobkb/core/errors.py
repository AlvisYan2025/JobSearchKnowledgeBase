"""Application errors, rendered as RFC 9457 problem details.

Every error response has the same shape::

    {
      "type": "about:blank",
      "title": "Not Found",
      "status": 404,
      "detail": "Document 0193... was not found.",
      "instance": "/v1/documents/0193...",
      "code": "not_found",
      "request_id": "..."
    }

``code`` is the stable, machine-readable identifier agents should branch on.
"""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from jobkb.core.logging import request_id_var

logger = logging.getLogger(__name__)

PROBLEM_CONTENT_TYPE = "application/problem+json"


class AppError(Exception):
    """Base class for errors that map to an HTTP problem response."""

    status_code: int = 500
    code: str = "internal_error"

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        extensions: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail or self.code)
        self.detail = detail
        if code is not None:
            self.code = code
        self.extensions = extensions or {}
        self.headers = headers or {}


class BadRequestError(AppError):
    status_code = 400
    code = "bad_request"


class UnauthorizedError(AppError):
    status_code = 401
    code = "unauthorized"

    def __init__(self, detail: str | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("headers", {"WWW-Authenticate": "Bearer"})
        super().__init__(detail, **kwargs)


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class PayloadTooLargeError(AppError):
    status_code = 413
    code = "payload_too_large"


class UnprocessableError(AppError):
    status_code = 422
    code = "unprocessable"


class NotSupportedError(AppError):
    status_code = 501
    code = "not_supported"


class ServiceUnavailableError(AppError):
    status_code = 503
    code = "service_unavailable"


def problem_body(
    *,
    status: int,
    code: str,
    detail: str | None = None,
    instance: str | None = None,
    extensions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
    }
    if detail:
        body["detail"] = detail
    if instance:
        body["instance"] = instance
    body["code"] = code
    if (request_id := request_id_var.get()) is not None:
        body["request_id"] = request_id
    if extensions:
        body.update(extensions)
    return body


def problem_response(
    *,
    status: int,
    code: str,
    detail: str | None = None,
    instance: str | None = None,
    extensions: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        problem_body(
            status=status, code=code, detail=detail, instance=instance, extensions=extensions
        ),
        status_code=status,
        media_type=PROBLEM_CONTENT_TYPE,
        headers=headers,
    )


_HTTP_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "unprocessable",
    429: "too_many_requests",
}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return problem_response(
            status=exc.status_code,
            code=exc.code,
            detail=exc.detail,
            instance=request.url.path,
            extensions=exc.extensions,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(part) for part in error["loc"]),
                "message": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        return problem_response(
            status=422,
            code="validation_error",
            detail="The request is not valid. See 'errors' for the fields at fault.",
            instance=request.url.path,
            extensions={"errors": errors},
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        # Safety net for races that application-level checks cannot rule out, such as
        # two requests creating the same unique thing at once. The database refused
        # the second; report a conflict rather than a server error.
        logger.warning("integrity error", extra={"constraint_error": str(exc.orig)})
        return problem_response(
            status=409,
            code="conflict",
            detail="The request conflicts with the current state of the resource. Retry.",
            instance=request.url.path,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail: str | None = exc.detail if isinstance(exc.detail, str) else None
        # Starlette fills in the status phrase when no detail is given; drop the duplicate.
        if detail == HTTPStatus(exc.status_code).phrase:
            detail = None
        return problem_response(
            status=exc.status_code,
            code=_HTTP_STATUS_CODES.get(exc.status_code, "http_error"),
            detail=detail,
            instance=request.url.path,
            headers=dict(exc.headers) if exc.headers else None,
        )
