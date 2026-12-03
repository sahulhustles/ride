"""Push device-token registration tests (Phase 5, AD-9)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.time import utcnow
from app.models.device_token import DeviceToken
from app.models.room import Room
from app.services.room_expiry import RoomExpiryService


async def _token_count(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(DeviceToken)) or 0


async def test_member_registers_a_device_token(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "fcm-token-guest-1", "platform": "android"},
        headers=guest_headers,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token"] == "fcm-token-guest-1"
    assert body["platform"] == "android"
    assert body["member_id"] == guest["member"]["id"]
    assert body["created_at"]
    assert body["last_seen_at"]


async def test_registration_is_idempotent_per_member_and_token(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    first = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "same-token", "platform": "android"},
        headers=guest_headers,
    )
    second = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "same-token", "platform": "ios"},
        headers=guest_headers,
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert second.json()["platform"] == "ios"
    assert await _token_count(db_session) == 1


async def test_delete_device_token(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    created = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "delete-me", "platform": "web"},
        headers=guest_headers,
    )
    device_id = created.json()["id"]

    response = await client.delete(
        f"/api/v1/rooms/{room['id']}/devices/{device_id}", headers=guest_headers
    )

    assert response.status_code == 204
    assert await _token_count(db_session) == 0

    missing = await client.delete(
        f"/api/v1/rooms/{room['id']}/devices/{device_id}", headers=guest_headers
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "device_token_not_found"


async def test_member_cannot_delete_another_members_token(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    organizer_token = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "organizer-token", "platform": "ios"},
        headers=auth_headers,
    )
    assert organizer_token.status_code == 201

    response = await client.delete(
        f"/api/v1/rooms/{room['id']}/devices/{organizer_token.json()['id']}",
        headers=guest_headers,
    )

    assert response.status_code == 404


async def test_non_member_cannot_register(
    client: AsyncClient,
    room: dict[str, Any],
) -> None:
    outsider = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "devices-outsider@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Outsider",
        },
    )
    assert outsider.status_code == 201
    outsider_headers = {"Authorization": f"Bearer {outsider.json()['access_token']}"}

    response = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "outsider-token", "platform": "android"},
        headers=outsider_headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "room_access_denied"


async def test_invalid_platform_is_rejected(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "token", "platform": "blackberry"},
        headers=guest_headers,
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "validation_error"


async def test_closing_a_room_deletes_its_device_tokens(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    for index, headers in enumerate((auth_headers, guest_headers)):
        response = await client.post(
            f"/api/v1/rooms/{room['id']}/devices",
            json={"token": f"token-{index}", "platform": "android"},
            headers=headers,
        )
        assert response.status_code == 201
    assert await _token_count(db_session) == 2

    close = await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)
    assert close.status_code == 200

    assert await _token_count(db_session) == 0


async def test_expiry_deletes_device_tokens(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest_headers: dict[str, str],
    db_session: AsyncSession,
    app: Any,
    settings: Settings,
) -> None:
    register = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "expiring-token", "platform": "ios"},
        headers=guest_headers,
    )
    assert register.status_code == 201

    room_row = await db_session.get(Room, UUID(room["id"]))
    assert room_row is not None
    room_row.expires_at = utcnow() - timedelta(seconds=1)
    await db_session.commit()

    expired = await RoomExpiryService(app.state.session_factory, settings).expire_once()

    assert UUID(room["id"]) in expired
    assert await _token_count(db_session) == 0


async def test_registration_rejects_closed_room(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
) -> None:
    close = await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)
    assert close.status_code == 200

    response = await client.post(
        f"/api/v1/rooms/{room['id']}/devices",
        json={"token": "late-token", "platform": "android"},
        headers=auth_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "room_closed"
