"""Health and readiness endpoint tests."""

from __future__ import annotations

from fastapi import FastAPI
from httpx import AsyncClient

from app.core.deps import get_redis


async def test_liveness_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "Convoy API",
        "version": "0.1.0",
        "environment": "test",
    }


async def test_readiness_reports_each_dependency(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "checks": {"database": "ok", "redis": "ok"},
    }


class _UnavailableRedis:
    """Stands in for a Redis client whose server is unreachable."""

    async def ping(self) -> bool:
        raise ConnectionError("redis is down")


async def test_readiness_returns_503_when_redis_is_down(app: FastAPI, client: AsyncClient) -> None:
    app.dependency_overrides[get_redis] = _UnavailableRedis
    try:
        response = await client.get("/api/v1/health/ready")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    body = response.json()
    assert body["detail"]["code"] == "service_unavailable"
    assert "redis" in body["detail"]["message"]


async def test_unknown_route_uses_shared_error_schema(client: AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "not_found", "message": "Not Found"}}
