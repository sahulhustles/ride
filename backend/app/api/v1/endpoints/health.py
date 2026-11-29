"""Liveness and readiness probes.

``/health`` is a pure process check; ``/health/ready`` verifies the dependencies the
API cannot serve without (PostgreSQL and Redis).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request, status
from sqlalchemy import text

from app.core.deps import EngineDep, RedisDep
from app.core.errors import ServiceUnavailableError
from app.schemas.errors import ErrorResponse
from app.schemas.health import HealthResponse, ReadinessResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Liveness probe")
async def health(request: Request) -> HealthResponse:
    """Report that the API process is up."""
    settings = request.app.state.settings
    return HealthResponse(
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse}},
    summary="Readiness probe",
)
async def readiness(engine: EngineDep, redis: RedisDep) -> ReadinessResponse:
    """Probe PostgreSQL and Redis; return 503 if either is unreachable."""
    checks: dict[str, str] = {}
    failures: list[str] = []

    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        logger.exception("readiness probe failed for database")
        checks["database"] = "error"
        failures.append("database")

    try:
        await redis.ping()
        checks["redis"] = "ok"
    except Exception:
        logger.exception("readiness probe failed for redis")
        checks["redis"] = "error"
        failures.append("redis")

    if failures:
        raise ServiceUnavailableError(f"unavailable dependencies: {', '.join(failures)}")

    return ReadinessResponse(checks=checks)
