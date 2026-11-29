"""The error envelope must be identical everywhere: ``{"detail": {code, message}}``."""

from __future__ import annotations

from typing import Any

from httpx import AsyncClient


def assert_error_envelope(body: Any, *, code: str) -> None:
    """Every failure uses exactly the shared error shape."""
    assert set(body) == {"detail"}, body
    detail = body["detail"]
    assert set(detail) == {"code", "message"}, detail
    assert isinstance(detail["code"], str) and detail["code"]
    assert isinstance(detail["message"], str) and detail["message"]
    assert detail["code"] == code


async def test_validation_errors_use_the_envelope(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "password": "short", "display_name": ""},
    )

    assert response.status_code == 422
    assert_error_envelope(response.json(), code="validation_error")


async def test_auth_errors_use_the_envelope(client: AsyncClient, room: dict[str, Any]) -> None:
    missing = await client.get(f"/api/v1/rooms/{room['id']}")
    assert missing.status_code == 401
    assert_error_envelope(missing.json(), code="missing_token")

    invalid = await client.get(
        f"/api/v1/rooms/{room['id']}",
        headers={"Authorization": "Bearer garbage"},
    )
    assert invalid.status_code == 401
    assert_error_envelope(invalid.json(), code="invalid_token")


async def test_not_found_errors_use_the_envelope(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    response = await client.get(
        "/api/v1/rooms/00000000-0000-0000-0000-000000000000", headers=auth_headers
    )

    assert response.status_code == 404
    assert_error_envelope(response.json(), code="room_not_found")


async def test_conflict_errors_use_the_envelope(
    client: AsyncClient, room: dict[str, Any], auth_headers: dict[str, str]
) -> None:
    await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)

    response = await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)

    assert response.status_code == 409
    assert_error_envelope(response.json(), code="room_already_closed")


async def test_openapi_documents_the_error_schema(client: AsyncClient) -> None:
    schema = (await client.get("/openapi.json")).json()
    components = schema["components"]["schemas"]
    assert set(components["ErrorDetail"]["properties"]) == {"code", "message"}
    assert components["ErrorResponse"]["properties"]["detail"] == {
        "$ref": "#/components/schemas/ErrorDetail"
    }

    # Every documented failure of a domain endpoint must reuse ErrorResponse.
    domain_paths = {
        path: operations for path, operations in schema["paths"].items() if "/health" not in path
    }
    assert domain_paths
    for path, operations in domain_paths.items():
        for method, operation in operations.items():
            for status_code, response in operation["responses"].items():
                if status_code.startswith("2"):
                    continue
                assert response["content"]["application/json"]["schema"] == {
                    "$ref": "#/components/schemas/ErrorResponse"
                }, f"{method.upper()} {path} {status_code}"
