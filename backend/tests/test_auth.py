"""Authentication tests (AD-1)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import create_user_token
from app.models.user import User
from tests.helpers import ORGANIZER_EMAIL, ORGANIZER_NAME, ORGANIZER_PASSWORD


async def test_register_returns_user_token(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "Rider@Example.com",
            "password": ORGANIZER_PASSWORD,
            "display_name": ORGANIZER_NAME,
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["principal"]["type"] == "user"
    assert body["principal"]["email"] == "rider@example.com"
    assert body["principal"]["display_name"] == ORGANIZER_NAME
    assert "password" not in body["principal"]


async def test_register_hashes_the_password(client: AsyncClient, db_session: AsyncSession) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": ORGANIZER_EMAIL,
            "password": ORGANIZER_PASSWORD,
            "display_name": ORGANIZER_NAME,
        },
    )

    user = await db_session.scalar(select(User).where(User.email == ORGANIZER_EMAIL))
    assert user is not None
    assert user.password_hash.startswith("$argon2id$")
    assert ORGANIZER_PASSWORD not in user.password_hash


async def test_register_rejects_duplicate_email(
    client: AsyncClient, organizer: dict[str, Any]
) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": ORGANIZER_EMAIL,
            "password": ORGANIZER_PASSWORD,
            "display_name": "Someone Else",
        },
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": {"code": "email_taken", "message": "email is already registered"}
    }


async def test_login_returns_user_token(client: AsyncClient, organizer: dict[str, Any]) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": ORGANIZER_EMAIL, "password": ORGANIZER_PASSWORD},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["principal"]["type"] == "user"
    assert body["principal"]["id"] == organizer["principal"]["id"]


async def test_login_rejects_wrong_password(client: AsyncClient, organizer: dict[str, Any]) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": ORGANIZER_EMAIL, "password": "not-the-password"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "detail": {
            "code": "invalid_credentials",
            "message": "invalid email or password",
        }
    }


async def test_login_does_not_reveal_unknown_email(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": ORGANIZER_PASSWORD},
    )

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_credentials"


async def test_expired_token_is_rejected(
    client: AsyncClient,
    organizer: dict[str, Any],
    room: dict[str, Any],
    settings: Settings,
) -> None:
    expired = create_user_token(
        UUID(organizer["principal"]["id"]),
        settings=settings,
        expires_delta=timedelta(minutes=-5),
    )

    response = await client.get(
        f"/api/v1/rooms/{room['id']}/members",
        headers={"Authorization": f"Bearer {expired}"},
    )

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "token_expired"


async def test_invalid_token_is_rejected(client: AsyncClient, room: dict[str, Any]) -> None:
    response = await client.get(
        f"/api/v1/rooms/{room['id']}",
        headers={"Authorization": "Bearer not-a-real-token"},
    )

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_token"


async def test_missing_token_is_rejected(client: AsyncClient, room: dict[str, Any]) -> None:
    response = await client.get(f"/api/v1/rooms/{room['id']}")

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "missing_token"


async def test_guest_token_is_scoped_to_its_room(
    client: AsyncClient,
    auth_headers: dict[str, str],
    guest_headers: dict[str, str],
) -> None:
    other = await client.post(
        "/api/v1/rooms",
        json={"title": "Some Other Ride"},
        headers=auth_headers,
    )
    assert other.status_code == 201
    other_id = other.json()["id"]

    members = await client.get(f"/api/v1/rooms/{other_id}/members", headers=guest_headers)
    assert members.status_code == 403
    assert members.json()["detail"]["code"] == "room_scope_mismatch"

    status = await client.post(
        f"/api/v1/rooms/{other_id}/statuses",
        json={"type": "wait"},
        headers=guest_headers,
    )
    assert status.status_code == 403
    assert status.json()["detail"]["code"] == "room_scope_mismatch"


async def test_guest_cannot_use_organizer_routes(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    create = await client.post(
        "/api/v1/rooms", json={"title": "Guest Attempt"}, headers=guest_headers
    )
    assert create.status_code == 403
    assert create.json()["detail"]["code"] == "user_required"

    close = await client.delete(f"/api/v1/rooms/{room['id']}", headers=guest_headers)
    assert close.status_code == 403
    assert close.json()["detail"]["code"] == "user_required"


async def test_registration_validates_password_length(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": ORGANIZER_EMAIL,
            "password": "short",
            "display_name": ORGANIZER_NAME,
        },
    )

    assert response.status_code == 422
    body = response.json()
    assert body["detail"]["code"] == "validation_error"
    assert "password" in body["detail"]["message"]
