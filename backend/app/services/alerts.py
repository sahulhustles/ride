"""Alert orchestration: detect idle, then dedupe/aggregate/persist/dispatch."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.domain.alerts import (
    AlertDispatchResult,
    AlertService,
    LoggingNotificationDispatcher,
    NotificationDispatcher,
)
from app.domain.idle_detection import detect_idle
from app.repositories.alert import AlertRepository
from app.repositories.location_sample import LocationSampleRepository

_DEFAULT_DISPATCHER = LoggingNotificationDispatcher()


async def evaluate_idle_for_member(
    session: AsyncSession,
    *,
    room_id: UUID,
    member_id: UUID,
    settings: Settings,
    dispatcher: NotificationDispatcher | None = None,
) -> AlertDispatchResult | None:
    """Run the idle engine on a member's recent history and handle any alert."""
    samples = await LocationSampleRepository(session).list_recent_ascending(
        member_id, limit=settings.location_history_limit
    )
    alert = detect_idle(
        samples,
        threshold_seconds=settings.idle_threshold_seconds,
        radius_meters=settings.dwell_radius_meters,
    )
    if alert is None:
        return None

    service = AlertService(
        AlertRepository(session),
        dispatcher or _DEFAULT_DISPATCHER,
        dedupe_window_seconds=settings.alert_dedupe_window_seconds,
        cluster_radius_meters=settings.dwell_radius_meters,
    )
    return await service.handle_idle_alert(room_id, alert)
