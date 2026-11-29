"""Status broadcast tests: send, active filter, authorization."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.models.status_event import StatusEvent
from tests.helpers import parse_dt


async def test_send_status_creates_expiring_event(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/statuses",
        json={"type": "coffee"},
        headers=guest_headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["type"] == "coffee"
    assert body["room_id"] == room["id"]
    assert body["member_id"] == guest["member"]["id"]
    lifetime = parse_dt(body["expires_at"]) - parse_dt(body["sent_at"])
    assert abs(lifetime - timedelta(minutes=15)) < timedelta(seconds=5)


async def test_send_status_rejects_unknown_type(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/statuses",
        json={"type": "nap"},
        headers=guest_headers,
    )

    assert response.status_code == 422
    body = response.json()
    assert body["detail"]["code"] == "validation_error"
    assert "type" in body["detail"]["message"]


async def test_active_statuses_exclude_expired_events(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    active = await client.post(
        f"/api/v1/rooms/{room['id']}/statuses",
        json={"type": "stuck"},
        headers=guest_headers,
    )
    assert active.status_code == 201

    now = utcnow()
    db_session.add(
        StatusEvent(
            room_id=UUID(room["id"]),
            member_id=UUID(guest["member"]["id"]),
            type="wait",
            sent_at=now - timedelta(minutes=10),
            expires_at=now - timedelta(minutes=1),
        )
    )
    await db_session.commit()

    response = await client.get(f"/api/v1/rooms/{room['id']}/statuses", headers=guest_headers)

    assert response.status_code == 200
    assert [event["id"] for event in response.json()] == [active.json()["id"]]


async def test_status_list_is_empty_initially(
    client: AsyncClient, room: dict[str, Any], guest_headers: dict[str, str]
) -> None:
    response = await client.get(f"/api/v1/rooms/{room['id']}/statuses", headers=guest_headers)

    assert response.status_code == 200
    assert response.json() == []


async def test_guest_cannot_send_status_to_another_room(
    client: AsyncClient,
    auth_headers: dict[str, str],
    guest_headers: dict[str, str],
) -> None:
    other = await client.post("/api/v1/rooms", json={"title": "Other Ride"}, headers=auth_headers)
    other_id = other.json()["id"]

    response = await client.post(
        f"/api/v1/rooms/{other_id}/statuses",
        json={"type": "wait"},
        headers=guest_headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "room_scope_mismatch"


async def test_organizer_can_send_status_as_a_member(
    client: AsyncClient,
    room: dict[str, Any],
    organizer: dict[str, Any],
    auth_headers: dict[str, str],
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/statuses",
        json={"type": "restroom"},
        headers=auth_headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["type"] == "restroom"

    members = await client.get(f"/api/v1/rooms/{room['id']}/members", headers=auth_headers)
    organizer_member = next(
        member for member in members.json() if member["user_id"] == organizer["principal"]["id"]
    )
    assert body["member_id"] == organizer_member["id"]


async def test_non_member_user_cannot_touch_statuses(
    client: AsyncClient, room: dict[str, Any]
) -> None:
    other = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "stranger@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Stranger",
        },
    )
    headers = {"Authorization": f"Bearer {other.json()['access_token']}"}

    send = await client.post(
        f"/api/v1/rooms/{room['id']}/statuses",
        json={"type": "wait"},
        headers=headers,
    )
    assert send.status_code == 403
    assert send.json()["detail"]["code"] == "not_a_member"

    read = await client.get(f"/api/v1/rooms/{room['id']}/statuses", headers=headers)
    assert read.status_code == 403
    assert read.json()["detail"]["code"] == "room_access_denied"


async def test_status_requires_authentication(client: AsyncClient, room: dict[str, Any]) -> None:
    response = await client.post(f"/api/v1/rooms/{room['id']}/statuses", json={"type": "wait"})

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "missing_token"


async def test_status_on_closed_room_returns_409(
    client: AsyncClient, room: dict[str, Any], auth_headers: dict[str, str]
) -> None:
    await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)

    response = await client.post(
        f"/api/v1/rooms/{room['id']}/statuses",
        json={"type": "wait"},
        headers=auth_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "room_closed"
