"""Alert broadcast wiring tests (Phase 5, AD-6)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.principal import GuestPrincipal
from app.core.time import utcnow
from app.domain.alerts import AlertNotification
from app.models.alert import Alert
from app.repositories.location_sample import LocationSampleRepository
from app.schemas.location import LocationBatchItem
from app.services.alerts import evaluate_idle_for_member
from app.services.location import LocationService

BASE = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)


@dataclass
class FakePubSub:
    """Records alert publishes; optionally checks a fresh DB session first."""

    session_factory: Any = None
    calls: list[tuple[UUID, str, dict[str, Any], UUID | None]] = field(default_factory=list)
    visible_at_publish: list[int] = field(default_factory=list)

    async def publish(
        self,
        room_id: UUID,
        message_type: str,
        payload: dict[str, Any],
        sender_id: UUID | None = None,
    ) -> int:
        if self.session_factory is not None:
            async with self.session_factory() as session:
                count = await session.scalar(select(func.count()).select_from(Alert))
            self.visible_at_publish.append(count or 0)
        self.calls.append((room_id, message_type, payload, sender_id))
        return 1


@dataclass
class RecordingDispatcher:
    notifications: list[AlertNotification] = field(default_factory=list)

    async def dispatch(self, notification: AlertNotification) -> None:
        self.notifications.append(notification)


async def _organizer_member_id(client: AsyncClient, room_id: UUID, headers: dict[str, str]) -> UUID:
    response = await client.get(f"/api/v1/rooms/{room_id}/members", headers=headers)
    organizer = next(m for m in response.json() if m["role"] == "organizer")
    return UUID(organizer["id"])


async def _insert_idle_trace(
    session: AsyncSession,
    member_id: UUID,
    *,
    latitude: float = 15.2993,
    longitude: float = 74.1240,
    base: datetime = BASE,
) -> None:
    repository = LocationSampleRepository(session)
    for index in range(6):
        await repository.create(
            member_id=member_id,
            latitude=latitude,
            longitude=longitude,
            motion_state="still",
            recorded_at=base + timedelta(minutes=index),
        )
    await session.commit()


async def _wait_for(notifications: list[AlertNotification]) -> None:
    for _ in range(100):
        if notifications:
            return
        await asyncio.sleep(0.01)
    pytest.fail("background dispatch never ran")


async def test_new_alert_is_broadcast_after_commit_and_pushed(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    db_session: AsyncSession,
    app: Any,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    member_id = await _organizer_member_id(client, room_id, auth_headers)
    await _insert_idle_trace(db_session, member_id)

    pubsub = FakePubSub(session_factory=app.state.session_factory)
    dispatcher = RecordingDispatcher()
    result = await evaluate_idle_for_member(
        db_session,
        room_id=room_id,
        member_id=member_id,
        settings=settings,
        dispatcher=dispatcher,
        pubsub=pubsub,  # type: ignore[arg-type]
    )

    assert result is not None and result.created is True
    # The row was committed before Redis was asked to fan it out.
    assert pubsub.visible_at_publish == [1]
    assert len(pubsub.calls) == 1
    published_room, message_type, payload, sender_id = pubsub.calls[0]
    assert published_room == room_id
    assert message_type == "alert"
    assert sender_id is None  # alerts reach every client, including the triggerer
    assert payload["room_id"] == str(room_id)
    assert payload["alert_type"] == "idle"
    assert payload["triggering_member_id"] == str(member_id)
    assert payload["member_ids"] == [str(member_id)]
    assert payload["latitude"] == 15.2993

    await _wait_for(dispatcher.notifications)
    assert dispatcher.notifications[0].alert_id == result.alert.id


async def test_dedupe_hit_is_not_broadcast_again(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    member_id = await _organizer_member_id(client, room_id, auth_headers)
    await _insert_idle_trace(db_session, member_id)
    pubsub = FakePubSub()

    first = await evaluate_idle_for_member(
        db_session,
        room_id=room_id,
        member_id=member_id,
        settings=settings,
        dispatcher=RecordingDispatcher(),
        pubsub=pubsub,  # type: ignore[arg-type]
    )
    second = await evaluate_idle_for_member(
        db_session,
        room_id=room_id,
        member_id=member_id,
        settings=settings,
        dispatcher=RecordingDispatcher(),
        pubsub=pubsub,  # type: ignore[arg-type]
    )

    assert first is not None and first.created is True
    assert second is not None and second.deduped is True
    assert len(pubsub.calls) == 1


async def test_spatial_merge_is_not_broadcast_again(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest: dict[str, Any],
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    organizer_id = await _organizer_member_id(client, room_id, auth_headers)
    guest_id = UUID(guest["member"]["id"])
    await _insert_idle_trace(db_session, organizer_id)
    await _insert_idle_trace(db_session, guest_id, latitude=15.29935, longitude=74.12405)
    pubsub = FakePubSub()

    first = await evaluate_idle_for_member(
        db_session,
        room_id=room_id,
        member_id=organizer_id,
        settings=settings,
        dispatcher=RecordingDispatcher(),
        pubsub=pubsub,  # type: ignore[arg-type]
    )
    merged = await evaluate_idle_for_member(
        db_session,
        room_id=room_id,
        member_id=guest_id,
        settings=settings,
        dispatcher=RecordingDispatcher(),
        pubsub=pubsub,  # type: ignore[arg-type]
    )

    assert first is not None and first.created is True
    assert merged is not None and merged.merged is True
    assert merged.created is False
    assert len(pubsub.calls) == 1


async def test_batch_ingestion_also_broadcasts_the_alert(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    db_session: AsyncSession,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    principal_data = guest["principal"]
    principal = GuestPrincipal(
        member_id=UUID(principal_data["member_id"]),
        guest_id=UUID(principal_data["id"]),
        room_id=room_id,
        display_name=principal_data["display_name"],
        role=principal_data["role"],
    )
    items = [
        LocationBatchItem(
            latitude=15.2993,
            longitude=74.1240,
            motion_state="still",
            recorded_at=utcnow() - timedelta(minutes=10 - index),
        )
        for index in range(6)
    ]
    pubsub = FakePubSub()
    dispatcher = RecordingDispatcher()

    response = await LocationService(
        db_session,
        settings,
        dispatcher,
        pubsub,  # type: ignore[arg-type]
    ).ingest_batch(room_id, principal, items)

    assert response.accepted == 6
    assert len(pubsub.calls) == 1
    assert pubsub.calls[0][1] == "alert"
    assert pubsub.calls[0][2]["triggering_member_id"] == str(principal.member_id)
    await _wait_for(dispatcher.notifications)
