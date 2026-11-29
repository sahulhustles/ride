"""Health and readiness response models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Liveness payload: the process is up and serving requests."""

    status: Literal["ok"] = "ok"
    service: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    """Readiness payload: required dependencies answered their probes."""

    status: Literal["ok"] = "ok"
    checks: dict[str, str] = Field(default_factory=dict)
