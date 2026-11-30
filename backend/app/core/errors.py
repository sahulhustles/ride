"""Typed application errors and the shared HTTP error schema.

Every error response — raised by our code or by Starlette/FastAPI — is normalised to
``{"detail": {"code": str, "message": str}}`` (AGENTS.md).
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

_STATUS_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    410: "gone",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


def error_body(code: str, message: str) -> dict[str, dict[str, str]]:
    """Build the canonical error body."""
    return {"detail": {"code": code, "message": message}}


class AppError(Exception):
    """Base class for errors that map onto the shared error schema."""

    status_code: int = 500
    code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class NotFoundError(AppError):
    """Requested resource does not exist."""

    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    """Request conflicts with current state."""

    status_code = 409
    code = "conflict"


class UnauthorizedError(AppError):
    """Credentials are missing, invalid, or expired."""

    status_code = 401
    code = "unauthorized"


class ForbiddenError(AppError):
    """The caller is authenticated but not allowed to do this."""

    status_code = 403
    code = "forbidden"


class UnprocessableError(AppError):
    """The request is well-formed but violates a business validation rule."""

    status_code = 422
    code = "validation_error"


class ServiceUnavailableError(AppError):
    """A required dependency (database, Redis, ...) is not reachable."""

    status_code = 503
    code = "service_unavailable"


def _message_from_detail(detail: Any) -> str:
    if isinstance(detail, str):
        return detail
    return "Request failed"


def register_exception_handlers(app: FastAPI) -> None:
    """Attach the shared error handlers to ``app``."""

    @app.exception_handler(AppError)
    async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        logger.warning(
            "application error on %s %s: %s (%s)",
            request.method,
            request.url.path,
            exc.message,
            exc.code,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.code, exc.message),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, "http_error")
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(code, _message_from_detail(exc.detail)),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = exc.errors()
        first = errors[0] if errors else {}
        location = ".".join(str(part) for part in first.get("loc", ()))
        message = (
            f"{location}: {first.get('msg', 'invalid request')}" if location else "invalid request"
        )
        return JSONResponse(
            status_code=422,
            content=error_body("validation_error", message),
        )
