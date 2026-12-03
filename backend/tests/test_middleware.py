"""HTTP middleware and production transport-safety tests (Phase 5, AD-10)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
async def local_client(settings: Settings) -> AsyncIterator[AsyncClient]:
    """A client for an app configured as local, to check the HSTS carve-out."""
    local_settings = settings.model_copy(
        update={"environment": "local", "public_base_url": "http://127.0.0.1:8000"}
    )
    application = create_app(local_settings)
    transport = ASGITransport(app=application)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client
    finally:
        await application.state.redis.aclose()
        await application.state.engine.dispose()


async def test_security_headers_are_added(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"


async def test_hsts_is_sent_outside_local(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")

    assert "strict-transport-security" in response.headers


async def test_hsts_is_absent_locally(local_client: AsyncClient) -> None:
    response = await local_client.get("/api/v1/health")

    assert response.status_code == 200
    assert "strict-transport-security" not in response.headers


async def test_trusted_host_allows_the_test_host(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")

    assert response.status_code == 200


async def test_trusted_host_rejects_an_unknown_host(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health", headers={"host": "attacker.example"})

    assert response.status_code == 400
    assert response.text == "Invalid host header"
