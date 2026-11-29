"""OpenAPI contract tests — the contract must export cleanly for the Dart SDK."""

from __future__ import annotations

from httpx import AsyncClient


async def test_openapi_schema_exports(client: AsyncClient) -> None:
    response = await client.get("/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "Convoy API"
    assert "/api/v1/health" in schema["paths"]

    ready = schema["paths"]["/api/v1/health/ready"]["get"]
    assert "503" in ready["responses"]
    assert ready["responses"]["503"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorResponse"
    }


async def test_docs_page_loads(client: AsyncClient) -> None:
    response = await client.get("/docs")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
