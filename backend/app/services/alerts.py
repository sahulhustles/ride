"""Alert orchestration: detect idle, then dedupe/aggregate/persist/broadcast.

Phase 5 adds the outbound WebSocket alert envelope and background push dispatch.
The alert row is committed before either side effect runs (AD-6): a client or a
push provider never observes an alert that the database rolled back.
"""

from __future__ import annotations

import asyncio
import logging
from typing import cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.constants import AlertType
from app.domain.alerts import (
    AlertDispatchResult,
    AlertNotification,
    AlertService,
    LoggingNotificationDispatcher,
    NotificationDispatcher,
)
from app.domain.idle_detection import detect_idle
from app.realtime.pubsub import PubSubManager
from app.repositories.alert import AlertRepository
from app.repositories.location_sample import LocationSampleRepository
from app.schemas.websocket import WebSocketAlertMessage

logger = logging.getLogger(__name__)

_DEFAULT_DISPATCHER = LoggingNotificationDispatcher()
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


async def _safe_dispatch(
    dispatcher: NotificationDispatcher,
    notification: AlertNotification,
) -> None:
    """Deliver one notification, swallowing provider errors (AD-6)."""
    try:
        await dispatcher.dispatch(notification)
    except Exception:
        logger.exception(
            "alert dispatch failed room=%s alert=%s", notification.room_id, notification.alert_id
        )


def _schedule_dispatch(
    dispatcher: NotificationDispatcher,
    notification: AlertNotification,
) -> None:
    """Run push delivery as a background task, off the request/WS path."""
    task = asyncio.create_task(_safe_dispatch(dispatcher, notification))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def _publish_alert(
    pubsub: PubSubManager,
    result: AlertDispatchResult,
) -> None:
    """Publish the created alert to the room channel (never before commit)."""
    alert = result.alert
    if alert is None or alert.latitude is None or alert.longitude is None:
        return
    payload = WebSocketAlertMessage(
        room_id=alert.room_id,
        alert_id=alert.id,
        alert_type=cast("AlertType", alert.type),
        member_ids=list(alert.member_ids),
        triggering_member_id=alert.member_id,
        latitude=alert.latitude,
        longitude=alert.longitude,
        created_at=alert.created_at,
    ).model_dump(mode="json")
    try:
        # Alerts are system events, so every connection (including the
        # triggering member) receives them.
        await pubsub.publish(alert.room_id, "alert", payload)
    except Exception:
        logger.exception("alert broadcast failed room=%s alert=%s", alert.room_id, alert.id)


async def evaluate_idle_for_member(
    session: AsyncSession,
    *,
    room_id: UUID,
    member_id: UUID,
    settings: Settings,
    dispatcher: NotificationDispatcher | None = None,
    pubsub: PubSubManager | None = None,
) -> AlertDispatchResult | None:
    """Run the idle engine on a member's recent history and handle any alert.

    Only a *newly created* alert row is broadcast and pushed. Dedupe-window hits
    and spatial merges are persisted updates, never duplicate notifications.
    """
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

    chosen_dispatcher = dispatcher or _DEFAULT_DISPATCHER
    service = AlertService(
        AlertRepository(session),
        chosen_dispatcher,
        dedupe_window_seconds=settings.alert_dedupe_window_seconds,
        cluster_radius_meters=settings.dwell_radius_meters,
    )
    result = await service.handle_idle_alert(room_id, alert, notify=False)
    if result is None or not result.created:
        return result

    # The create/update call only flushed; commit before any observer can see it.
    await session.commit()
    if pubsub is not None:
        await _publish_alert(pubsub, result)
    if result.notification is not None:
        _schedule_dispatch(chosen_dispatcher, result.notification)
    return result
