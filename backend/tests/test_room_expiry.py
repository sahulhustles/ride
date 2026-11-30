"""Room TTL expiry task tests (Phase 4, AD-3)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.time import utcnow
from app.models.location_sample import LocationSample
from app.models.room import Room
from app.repositories.location_sample import LocationSampleRepository
from app.services.room_expiry import RoomExpiryService


async def _organizer_member_id(client: AsyncClient, room_id: UUID, headers: dict[str, str]) -> UUID:
    response = await client.get(f"/api/v1/rooms/{room_id}/members", headers=headers)
    organizer = next(m for m in response.json() if m["role"] == "organizer")
    return UUID(organizer["id"])


async def test_expired_room_is_closed_and_locations_wiped(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    db_session: AsyncSession,
    app: Any,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    member_id = await _organizer_member_id(client, room_id, auth_headers)

    room_row = await db_session.get(Room, room_id)
    assert room_row is not None
    room_row.expires_at = utcnow() + timedelta(seconds=1)
    await LocationSampleRepository(db_session).create(
        member_id=member_id,
        latitude=15.2993,
        longitude=74.1240,
        motion_state="moving",
        recorded_at=utcnow(),
    )
    await db_session.commit()

    await asyncio.sleep(1.05)

    expired = await RoomExpiryService(app.state.session_factory, settings).expire_once()

    assert room_id in expired
    db_session.expire_all()
    closed_room = await db_session.get(Room, room_id)
    assert closed_room is not None
    assert closed_room.closed_at is not None
    remaining = await db_session.scalar(
        select(func.count())
        .select_from(LocationSample)
        .where(LocationSample.member_id == member_id)
    )
    assert remaining == 0


async def test_unexpired_room_is_untouched(
    client: AsyncClient,
    room: dict[str, Any],
    app: Any,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])

    expired = await RoomExpiryService(app.state.session_factory, settings).expire_once()

    assert room_id not in expired


async def test_expiry_publishes_room_expired(
    client: AsyncClient,
    room: dict[str, Any],
    db_session: AsyncSession,
    app: Any,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    room_row = await db_session.get(Room, room_id)
    assert room_row is not None
    room_row.expires_at = utcnow() - timedelta(seconds=1)
    await db_session.commit()

    class FakePubSub:
        def __init__(self) -> None:
            self.calls: list[tuple[UUID, str, dict[str, Any]]] = []

        async def publish(
            self,
            room_id: UUID,
            message_type: str,
            payload: dict[str, Any],
            sender_id: UUID | None = None,
        ) -> int:
            self.calls.append((room_id, message_type, payload))
            return 1

    pubsub = FakePubSub()
    service = RoomExpiryService(app.state.session_factory, settings, pubsub)  # type: ignore[arg-type]

    expired = await service.expire_once()

    assert room_id in expired
    assert pubsub.calls
    assert pubsub.calls[0][0] == room_id
    assert pubsub.calls[0][1] == "room_expired"
