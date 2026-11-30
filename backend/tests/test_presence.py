"""Presence REST endpoint tests.

The endpoint joins durable room membership (Postgres) with ephemeral presence
(Redis). A live WebSocket connection is used where presence must be online.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any
from uuid import UUID

import pytest
from redis.asyncio import Redis

from app.core.config import Settings
from tests.helpers import ORGANIZER_EMAIL, ORGANIZER_NAME, ORGANIZER_PASSWORD

PRESENCE_KEYS = {"member_id", "display_name", "online", "last_seen_at", "is_stale"}


def _register_and_create_room(client: Any) -> tuple[dict[str, Any], str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": ORGANIZER_EMAIL,
            "password": ORGANIZER_PASSWORD,
            "display_name": ORGANIZER_NAME,
        },
    )
    assert reg.status_code == 201, reg.text
    token = reg.json()["access_token"]

    room_resp = client.post(
        "/api/v1/rooms",
        json={"title": "Presence Ride"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert room_resp.status_code == 201, room_resp.text
    return room_resp.json(), token


def _get_organizer_member_id(client: Any, room_id: UUID, token: str) -> UUID:
    response = client.get(
        f"/api/v1/rooms/{room_id}/members",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    organizer = next(m for m in response.json() if m["role"] == "organizer")
    return UUID(organizer["id"])


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _entry_for(entries: list[dict[str, Any]], member_id: UUID) -> dict[str, Any]:
    return next(entry for entry in entries if entry["member_id"] == str(member_id))


async def _wait_until_offline(
    client: Any, room_id: UUID, token: str, member_id: UUID, *, max_wait: float = 1.0
) -> dict[str, Any]:
    """Poll the presence endpoint until the member is offline (disconnect cleanup)."""
    deadline = time.monotonic() + max_wait
    entry: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/rooms/{room_id}/presence", headers=_auth(token))
        assert response.status_code == 200
        entry = _entry_for(response.json(), member_id)
        if entry["online"] is False:
            return entry
        await asyncio.sleep(0.05)
    assert entry is not None
    return entry


@pytest.mark.asyncio
async def test_connected_member_shows_online(ws_client: Any) -> None:
    """A member with an open WebSocket is online with a last-seen timestamp."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    member_id = _get_organizer_member_id(ws_client, room_id, token)

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

        response = ws_client.get(f"/api/v1/rooms/{room_id}/presence", headers=_auth(token))

    assert response.status_code == 200
    entries = response.json()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["member_id"] == str(member_id)
    assert entry["display_name"] == ORGANIZER_NAME
    assert entry["online"] is True
    assert entry["is_stale"] is False
    assert entry["last_seen_at"] is not None


@pytest.mark.asyncio
async def test_disconnected_member_shows_offline(ws_client: Any) -> None:
    """After a clean disconnect the member is offline, not stale."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    member_id = _get_organizer_member_id(ws_client, room_id, token)

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

    entry = await _wait_until_offline(ws_client, room_id, token, member_id)
    assert entry["online"] is False
    assert entry["is_stale"] is False
    assert entry["last_seen_at"] is None


@pytest.mark.asyncio
async def test_member_older_than_threshold_is_stale(
    ws_client: Any, redis_client: Redis, settings: Settings
) -> None:
    """A last-seen older than the threshold is offline and stale."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    member_id = _get_organizer_member_id(ws_client, room_id, token)

    key = f"room:{room_id}:presence:{member_id}"
    stale_age = settings.member_stale_after_seconds + 5
    await redis_client.setex(
        key,
        settings.member_stale_after_seconds * 2,
        time.time() - stale_age,
    )

    response = ws_client.get(f"/api/v1/rooms/{room_id}/presence", headers=_auth(token))

    assert response.status_code == 200
    entry = _entry_for(response.json(), member_id)
    assert entry["online"] is False
    assert entry["is_stale"] is True
    assert entry["last_seen_at"] is not None


@pytest.mark.asyncio
async def test_non_member_cannot_read_presence(ws_client: Any) -> None:
    """A user who is not a member of the room gets 403."""
    room, _ = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])

    other = ws_client.post(
        "/api/v1/auth/register",
        json={
            "email": "presence-outsider@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Outsider",
        },
    )
    assert other.status_code == 201
    outsider_token = other.json()["access_token"]

    response = ws_client.get(f"/api/v1/rooms/{room_id}/presence", headers=_auth(outsider_token))

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "room_access_denied"


@pytest.mark.asyncio
async def test_presence_response_matches_schema(ws_client: Any) -> None:
    """Every member appears once with the documented envelope."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])

    guest = ws_client.post(
        f"/api/v1/rooms/{room['code']}/join",
        json={"display_name": "Guest Rider"},
    )
    assert guest.status_code == 201

    response = ws_client.get(f"/api/v1/rooms/{room_id}/presence", headers=_auth(token))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    entries = response.json()
    assert len(entries) == 2
    assert {entry["display_name"] for entry in entries} == {
        ORGANIZER_NAME,
        "Guest Rider",
    }
    for entry in entries:
        assert set(entry) == PRESENCE_KEYS
        assert isinstance(entry["online"], bool)
        assert isinstance(entry["is_stale"], bool)
        assert entry["last_seen_at"] is None
        UUID(entry["member_id"])
