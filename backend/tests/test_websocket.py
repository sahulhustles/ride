"""WebSocket realtime integration tests (Phase 3).

Uses ``starlette.testclient.TestClient`` for HTTP setup and WebSocket
connections, since httpx 0.29's ASGITransport lacks ``websocket_connect``.

The app under test is built inside the ``ws_client`` fixture so that the
TestClient's portal event loop owns the engine and Redis client for the whole
lifetime of the test (the app's lifespan disposes them on exit).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any
from uuid import UUID

import pytest
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.config import Settings
from app.models.alert import Alert
from app.models.location_sample import LocationSample
from app.realtime.connection_manager import ConnectionManager
from app.realtime.presence import PresenceManager
from app.realtime.pubsub import PubSubManager
from tests.helpers import ORGANIZER_EMAIL, ORGANIZER_NAME, ORGANIZER_PASSWORD


class FakeWebSocket:
    """Minimal stand-in for a Starlette WebSocket in pub/sub unit tests."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, message: dict[str, Any]) -> None:
        self.sent.append(message)


def _register_and_create_room(client: Any) -> tuple[dict[str, Any], str]:
    """Register organizer + create room. Returns (room, token)."""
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
    headers = {"Authorization": f"Bearer {token}"}

    room_resp = client.post("/api/v1/rooms", json={"title": "Realtime Ride"}, headers=headers)
    assert room_resp.status_code == 201, room_resp.text
    return room_resp.json(), token


def _get_organizer_member_id(client: Any, room_id: UUID, token: str) -> UUID:
    headers = {"Authorization": f"Bearer {token}"}
    member_resp = client.get(f"/api/v1/rooms/{room_id}/members", headers=headers)
    assert member_resp.status_code == 200
    members = member_resp.json()
    organizer = next(m for m in members if m["role"] == "organizer")
    return UUID(organizer["id"])


def _join_guest(client: Any, room: dict[str, Any]) -> dict[str, Any]:
    guest_join = client.post(
        f"/api/v1/rooms/{room['code']}/join",
        json={"display_name": "Guest Rider"},
    )
    assert guest_join.status_code == 201, guest_join.text
    return guest_join.json()


def _receive_until(ws: Any, expected_type: str, *, max_messages: int = 10) -> dict[str, Any]:
    """Read frames until one of ``expected_type`` arrives, answering pings."""
    for _ in range(max_messages):
        message = ws.receive_json()
        if message["type"] == "ping":
            ws.send_json({"type": "pong"})
            continue
        if message["type"] == expected_type:
            return message
    raise AssertionError(f"did not receive a {expected_type!r} frame")


def _location_payload(member_id: UUID, latitude: float = 15.2993) -> dict[str, Any]:
    return {
        "member_id": str(member_id),
        "latitude": latitude,
        "longitude": 74.1240,
        "motion_state": "moving",
        "accuracy_m": 5.0,
        "heading": 90.0,
        "recorded_at": "2026-11-29T10:00:00+00:00",
    }


async def _latest_sample(db_engine: AsyncEngine, member_id: UUID) -> LocationSample | None:
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with session_factory() as session:
        return await session.scalar(
            select(LocationSample)
            .where(LocationSample.member_id == member_id)
            .order_by(LocationSample.id.desc())
            .limit(1)
        )


async def _count_samples(db_engine: AsyncEngine, member_id: UUID) -> int:
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with session_factory() as session:
        return (
            await session.scalar(
                select(func.count())
                .select_from(LocationSample)
                .where(LocationSample.member_id == member_id)
            )
            or 0
        )


@pytest.mark.asyncio
async def test_two_clients_share_location_over_websocket(ws_client: Any) -> None:
    """Two WS clients in the same room: one sends a location, the other receives it."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    organizer_member_id = _get_organizer_member_id(ws_client, room_id, token)
    guest = _join_guest(ws_client, room)
    guest_token = guest["access_token"]

    with (
        ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws_organizer,
        ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={guest_token}") as ws_guest,
    ):
        ws_organizer.send_json(
            {"type": "location", "payload": _location_payload(organizer_member_id)}
        )

        received = _receive_until(ws_guest, "location")
        assert received["payload"]["member_id"] == str(organizer_member_id)
        assert received["payload"]["latitude"] == 15.2993
        assert received["payload"]["motion_state"] == "moving"
        assert received["payload"]["role"] == "organizer"


@pytest.mark.asyncio
async def test_websocket_heartbeat_ping_pong(ws_client: Any) -> None:
    """Client can send ping and receive pong."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        assert pong["type"] == "pong"


@pytest.mark.asyncio
async def test_websocket_guest_cannot_join_wrong_room(ws_client: Any) -> None:
    """A guest token scoped to room A cannot connect to room B's WebSocket."""
    room_a, token = _register_and_create_room(ws_client)
    headers = {"Authorization": f"Bearer {token}"}
    room_b_resp = ws_client.post("/api/v1/rooms", json={"title": "Other Ride"}, headers=headers)
    assert room_b_resp.status_code == 201
    room_b_id = UUID(room_b_resp.json()["id"])

    guest = _join_guest(ws_client, room_a)

    with (
        pytest.raises(Exception),  # noqa: B017 -- any handshake failure is the expected outcome
        ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_b_id}?token={guest['access_token']}"),
    ):
        pytest.fail("guest token for room A must not connect to room B")


@pytest.mark.asyncio
async def test_websocket_invalid_message_type(ws_client: Any) -> None:
    """Sending an unknown message type returns an error."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "frobnicate"})
        received = ws.receive_json()
        assert received["type"] == "error"
        assert received["payload"]["code"] == "unknown_message_type"


@pytest.mark.asyncio
async def test_websocket_location_persisted_to_db(ws_client: Any, db_engine: AsyncEngine) -> None:
    """A location sent over WS is persisted with its motion state."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    organizer_member_id = _get_organizer_member_id(ws_client, room_id, token)

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "location", "payload": _location_payload(organizer_member_id)})
        # The ping is processed after the location (same FIFO socket), so the
        # location insert has committed by the time the pong arrives.
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

    sample = await _latest_sample(db_engine, organizer_member_id)
    assert sample is not None
    assert sample.latitude == 15.2993
    assert sample.longitude == 74.1240
    assert sample.motion_state == "moving"
    assert sample.accuracy_m == 5.0
    assert sample.heading == 90.0


@pytest.mark.asyncio
async def test_websocket_persists_in_vehicle_motion_state(
    ws_client: Any, db_engine: AsyncEngine
) -> None:
    """A device-supplied ``in_vehicle`` motion state is persisted verbatim (AD-5)."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    organizer_member_id = _get_organizer_member_id(ws_client, room_id, token)
    payload = _location_payload(organizer_member_id)
    payload["motion_state"] = "in_vehicle"

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "location", "payload": payload})
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

    sample = await _latest_sample(db_engine, organizer_member_id)
    assert sample is not None
    assert sample.motion_state == "in_vehicle"


@pytest.mark.asyncio
async def test_websocket_motion_state_defaults_to_unknown(
    ws_client: Any, db_engine: AsyncEngine
) -> None:
    """Omitting ``motion_state`` stores ``unknown`` (schema default, AD-5)."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    organizer_member_id = _get_organizer_member_id(ws_client, room_id, token)
    payload = _location_payload(organizer_member_id)
    del payload["motion_state"]

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "location", "payload": payload})
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

    sample = await _latest_sample(db_engine, organizer_member_id)
    assert sample is not None
    assert sample.motion_state == "unknown"


@pytest.mark.asyncio
async def test_websocket_invalid_motion_state_is_rejected(
    ws_client: Any, db_engine: AsyncEngine
) -> None:
    """An invalid ``motion_state`` is rejected and nothing is persisted."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    organizer_member_id = _get_organizer_member_id(ws_client, room_id, token)
    payload = _location_payload(organizer_member_id)
    payload["motion_state"] = "flying"

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "location", "payload": payload})
        ws.send_json({"type": "ping"})
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["payload"]["code"] == "validation_error"
        assert ws.receive_json()["type"] == "pong"

    assert await _count_samples(db_engine, organizer_member_id) == 0


@pytest.mark.asyncio
async def test_websocket_status_over_ws(ws_client: Any) -> None:
    """A status sent by the guest is broadcast to the organizer."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    guest = _join_guest(ws_client, room)
    guest_member_id = guest["principal"]["member_id"]

    with (
        ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws_organizer,
        ws_client.websocket_connect(
            f"/api/v1/ws/rooms/{room_id}?token={guest['access_token']}"
        ) as ws_guest,
    ):
        ws_guest.send_json(
            {
                "type": "status",
                "payload": {
                    "member_id": str(guest_member_id),
                    "status_type": "coffee",
                    "sent_at": "2026-11-29T10:01:00+00:00",
                },
            }
        )

        received = _receive_until(ws_organizer, "status")
        assert received["payload"]["status_type"] == "coffee"
        assert received["payload"]["member_id"] == str(guest_member_id)


@pytest.mark.asyncio
async def test_websocket_last_n_locations_stored(
    ws_client: Any, db_engine: AsyncEngine, settings: Settings
) -> None:
    """Only the newest N samples per member are retained."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    organizer_member_id = _get_organizer_member_id(ws_client, room_id, token)
    limit = settings.location_history_limit
    sent = limit + 20

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        for index in range(sent):
            ws.send_json(
                {
                    "type": "location",
                    "payload": _location_payload(
                        organizer_member_id, latitude=15.0 + index * 0.001
                    ),
                }
            )
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

    async with db_engine.connect() as connection:
        count = await connection.scalar(
            select(func.count())
            .select_from(LocationSample)
            .where(LocationSample.member_id == organizer_member_id)
        )
        newest_latitude = await connection.scalar(
            select(LocationSample.latitude)
            .where(LocationSample.member_id == organizer_member_id)
            .order_by(LocationSample.id.desc())
            .limit(1)
        )

    assert count == limit
    assert newest_latitude == pytest.approx(15.0 + (sent - 1) * 0.001)


@pytest.mark.asyncio
async def test_websocket_presence_offline_after_disconnect(
    ws_client: Any, redis_client: Redis
) -> None:
    """Connecting marks presence online; disconnecting removes the presence key."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    organizer_member_id = _get_organizer_member_id(ws_client, room_id, token)
    key = f"room:{room_id}:presence:{organizer_member_id}"

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
        assert await redis_client.get(key) is not None

    for _ in range(20):
        if await redis_client.get(key) is None:
            break
        await asyncio.sleep(0.05)
    assert await redis_client.get(key) is None


@pytest.mark.asyncio
async def test_presence_goes_stale_after_threshold(redis_client: Redis, settings: Settings) -> None:
    """A presence entry older than the stale threshold is no longer online."""
    presence = PresenceManager(redis_client, settings)
    room_id = UUID("11111111-1111-1111-1111-111111111111")
    member_id = UUID("22222222-2222-2222-2222-222222222222")
    key = presence._key(room_id, member_id)

    await presence.mark_online(room_id, member_id)
    assert await presence.get_online_members(room_id) == [member_id]
    assert await presence.get_stale_members(room_id) == []

    # Backdate the last-seen timestamp beyond the threshold, keeping the TTL
    # alive so the key still exists but the member is stale.
    stale_age = settings.member_stale_after_seconds + 5
    await redis_client.setex(key, settings.member_stale_after_seconds * 2, time.time() - stale_age)

    assert await presence.get_online_members(room_id) == []
    assert await presence.get_stale_members(room_id) == [member_id]

    await presence.mark_offline(room_id, member_id)
    assert await presence.get_last_seen(room_id, member_id) is None


@pytest.mark.asyncio
async def test_pubsub_fanout_and_room_isolation(redis_client: Redis) -> None:
    """A publish reaches other workers' connections, but not other rooms."""
    room_a = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    room_b = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
    sender = UUID("33333333-3333-3333-3333-333333333333")
    other = UUID("44444444-4444-4444-4444-444444444444")

    manager = ConnectionManager()
    sender_ws = FakeWebSocket()
    other_ws = FakeWebSocket()
    manager.connect(room_a, sender, sender_ws)  # type: ignore[arg-type]
    manager.connect(room_a, other, other_ws)  # type: ignore[arg-type]

    subscriber = PubSubManager(redis_client, manager)
    publisher = PubSubManager(redis_client, manager)
    try:
        await subscriber.subscribe(room_a)
        await asyncio.sleep(0.1)

        # A message from another worker reaches the room's other connection
        # but never the sender (the sender already has the data).
        await publisher.publish(
            room_a,
            "location",
            {"room_id": str(room_a), "member_id": str(sender), "latitude": 1.0},
            sender_id=sender,
        )
        for _ in range(40):
            if other_ws.sent:
                break
            await asyncio.sleep(0.05)
        assert len(other_ws.sent) == 1
        assert other_ws.sent[0]["type"] == "location"
        assert sender_ws.sent == []

        # Publishing to room B must not leak into room A.
        await publisher.publish(
            room_b,
            "location",
            {"room_id": str(room_b), "member_id": str(sender), "latitude": 2.0},
            sender_id=sender,
        )
        await asyncio.sleep(0.3)
        assert len(other_ws.sent) == 1
    finally:
        await subscriber.stop()
        await publisher.stop()


@pytest.mark.asyncio
async def test_websocket_still_trace_creates_idle_alert(
    ws_client: Any, db_engine: AsyncEngine
) -> None:
    """A still dwell over the threshold produces exactly one persisted alert."""
    room, token = _register_and_create_room(ws_client)
    room_id = UUID(room["id"])
    organizer_member_id = _get_organizer_member_id(ws_client, room_id, token)

    with ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as ws:
        for index in range(7):
            payload = _location_payload(organizer_member_id)
            payload["motion_state"] = "still"
            payload["recorded_at"] = f"2026-11-29T10:0{index}:00+00:00"
            ws.send_json({"type": "location", "payload": payload})
        ws.send_json({"type": "ping"})
        messages: list[dict[str, Any]] = []
        for _ in range(20):
            message = ws.receive_json()
            messages.append(message)
            if message["type"] == "pong":
                break

    # The alert is broadcast to the room before the ping is answered (AD-6).
    alert_messages = [message for message in messages if message["type"] == "alert"]
    assert len(alert_messages) == 1
    alert_payload = alert_messages[0]["payload"]
    assert alert_payload["room_id"] == str(room_id)
    assert alert_payload["alert_type"] == "idle"
    assert alert_payload["triggering_member_id"] == str(organizer_member_id)
    assert alert_payload["member_ids"] == [str(organizer_member_id)]

    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with session_factory() as session:
        count = await session.scalar(
            select(func.count()).select_from(Alert).where(Alert.member_id == organizer_member_id)
        )

    assert count == 1
