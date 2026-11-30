"""Alert deduplication, spatial aggregation, and notification tests (Phase 4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.alerts import AlertNotification, AlertService
from app.domain.idle_detection import IdleAlert
from app.models.alert import Alert
from app.repositories.alert import AlertRepository

BASE = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
ROOM_ID = UUID("11111111-1111-1111-1111-111111111111")
MEMBER_A = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
MEMBER_B = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")


@dataclass
class FakeAlert:
    id: UUID
    room_id: UUID
    member_id: UUID
    type: str
    latitude: float | None
    longitude: float | None
    member_ids: list[UUID]
    created_at: datetime
    resolved_at: datetime | None = None


class FakeStore:
    def __init__(self) -> None:
        self.alerts: list[FakeAlert] = []

    async def find_recent(self, room_id: UUID, alert_type: str, since: datetime) -> list[FakeAlert]:
        return [
            alert
            for alert in self.alerts
            if alert.room_id == room_id
            and alert.type == alert_type
            and alert.created_at >= since
            and alert.resolved_at is None
        ]

    async def create(
        self,
        *,
        room_id: UUID,
        member_id: UUID,
        alert_type: str,
        latitude: float,
        longitude: float,
        member_ids: list[UUID],
        created_at: datetime,
    ) -> FakeAlert:
        alert = FakeAlert(
            id=uuid4(),
            room_id=room_id,
            member_id=member_id,
            type=alert_type,
            latitude=latitude,
            longitude=longitude,
            member_ids=list(member_ids),
            created_at=created_at,
        )
        self.alerts.append(alert)
        return alert

    async def update_members(self, alert_id: UUID, member_ids: list[UUID]) -> None:
        for alert in self.alerts:
            if alert.id == alert_id:
                alert.member_ids = list(member_ids)
                return


@dataclass
class RecordingDispatcher:
    notifications: list[AlertNotification] = field(default_factory=list)

    async def dispatch(self, notification: AlertNotification) -> None:
        self.notifications.append(notification)


def _idle(member_id: UUID, *, latitude: float = 15.2993, longitude: float = 74.1240) -> IdleAlert:
    return IdleAlert(
        member_id=member_id,
        latitude=latitude,
        longitude=longitude,
        since=BASE - timedelta(seconds=300),
        detected_at=BASE,
        sample_count=6,
    )


def _service(store: FakeStore, dispatcher: RecordingDispatcher) -> AlertService:
    return AlertService(
        store,
        dispatcher,
        dedupe_window_seconds=600,
        cluster_radius_meters=50,
    )


async def test_first_idle_alert_is_created_and_dispatched() -> None:
    store = FakeStore()
    dispatcher = RecordingDispatcher()

    result = await _service(store, dispatcher).handle_idle_alert(ROOM_ID, _idle(MEMBER_A), now=BASE)

    assert result.created is True
    assert result.merged is False
    assert len(store.alerts) == 1
    assert store.alerts[0].type == "idle"
    assert len(dispatcher.notifications) == 1
    assert dispatcher.notifications[0].member_ids == (MEMBER_A,)


async def test_same_member_inside_window_is_deduped() -> None:
    store = FakeStore()
    dispatcher = RecordingDispatcher()
    service = _service(store, dispatcher)

    await service.handle_idle_alert(ROOM_ID, _idle(MEMBER_A), now=BASE)
    second = await service.handle_idle_alert(ROOM_ID, _idle(MEMBER_A), now=BASE)

    assert second.deduped is True
    assert len(store.alerts) == 1
    assert len(dispatcher.notifications) == 1


async def test_nearby_members_are_aggregated_into_one_alert() -> None:
    store = FakeStore()
    dispatcher = RecordingDispatcher()
    service = _service(store, dispatcher)

    await service.handle_idle_alert(ROOM_ID, _idle(MEMBER_A), now=BASE)
    merged = await service.handle_idle_alert(
        ROOM_ID,
        _idle(MEMBER_B, latitude=15.29935, longitude=74.12405),
        now=BASE,
    )

    assert merged.merged is True
    assert len(store.alerts) == 1
    assert set(store.alerts[0].member_ids) == {MEMBER_A, MEMBER_B}
    assert len(dispatcher.notifications) == 2
    assert dispatcher.notifications[1].aggregated is True
    assert set(dispatcher.notifications[1].member_ids) == {MEMBER_A, MEMBER_B}


async def test_distant_members_get_separate_alerts() -> None:
    store = FakeStore()
    dispatcher = RecordingDispatcher()
    service = _service(store, dispatcher)

    await service.handle_idle_alert(ROOM_ID, _idle(MEMBER_A), now=BASE)
    result = await service.handle_idle_alert(
        ROOM_ID,
        _idle(MEMBER_B, latitude=15.5, longitude=74.5),
        now=BASE,
    )

    assert result.created is True
    assert len(store.alerts) == 2


async def test_same_member_after_window_gets_a_new_alert() -> None:
    store = FakeStore()
    dispatcher = RecordingDispatcher()
    service = _service(store, dispatcher)

    await service.handle_idle_alert(ROOM_ID, _idle(MEMBER_A), now=BASE)
    later = await service.handle_idle_alert(
        ROOM_ID,
        _idle(MEMBER_A),
        now=BASE + timedelta(seconds=601),
    )

    assert later.created is True
    assert len(store.alerts) == 2


async def test_alert_is_persisted_to_the_database(
    client: Any,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """The SQLAlchemy store writes a real Alert row."""
    members = await client.get(f"/api/v1/rooms/{room['id']}/members", headers=auth_headers)
    organizer = next(m for m in members.json() if m["role"] == "organizer")
    member_id = UUID(organizer["id"])
    dispatcher = RecordingDispatcher()

    service = AlertService(
        AlertRepository(db_session),
        dispatcher,
        dedupe_window_seconds=600,
        cluster_radius_meters=50,
    )
    result = await service.handle_idle_alert(UUID(room["id"]), _idle(member_id), now=BASE)
    await db_session.commit()

    assert result.created is True
    persisted = await db_session.scalar(select(Alert).where(Alert.member_id == member_id))
    assert persisted is not None
    assert persisted.type == "idle"
    assert persisted.member_ids == [member_id]
    assert persisted.latitude == 15.2993
    assert len(dispatcher.notifications) == 1
