"""Reusable OpenAPI error responses (the real bodies all use ``ErrorResponse``)."""

from __future__ import annotations

from typing import Any

from app.schemas.errors import ErrorResponse

ResponseMap = dict[int | str, dict[str, Any]]

VALIDATION_ERROR: ResponseMap = {
    422: {"model": ErrorResponse, "description": "Validation error"},
}

AUTH_ERRORS: ResponseMap = {
    401: {"model": ErrorResponse, "description": "Missing or invalid token"},
    403: {"model": ErrorResponse, "description": "Not allowed"},
}

NOT_FOUND: ResponseMap = {
    404: {"model": ErrorResponse, "description": "Resource not found"},
}

CONFLICT: ResponseMap = {
    409: {"model": ErrorResponse, "description": "Conflicts with current state"},
}
