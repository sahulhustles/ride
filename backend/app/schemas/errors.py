"""Canonical error schema: ``{"detail": {"code": str, "message": str}}``."""

from __future__ import annotations

from pydantic import BaseModel


class ErrorDetail(BaseModel):
    """Machine-readable error code plus a human-readable message."""

    code: str
    message: str


class ErrorResponse(BaseModel):
    """Wrapper matching the shared error body."""

    detail: ErrorDetail
