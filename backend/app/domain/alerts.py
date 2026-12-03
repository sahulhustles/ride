"""Alert aggregation, deduplication, and notification dispatch (Phase 4).

This module is still pure: persistence and delivery are injected as protocols, so
the rules can be unit-tested without a database or a push provider. The
SQLAlchemy-backed store lives in ``app.repositories.alert`` and the service wiring
in ``app.services.alerts``.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.domain.idle_detection import IdleAlert, haversine_meters

logger = logging.getLogger(__name__)


class AlertLike(Protocol):
    """Structural view of a persisted alert (satisfied by the ORM model)."""

    id: UUID
    room_id: UUID
    member_id: UUID
    type: str
    latitude: float | None
    longitude: float | None
    member_ids: list[UUID]
    created_at: datetime
    resolved_at: datetime | None


class AlertStore(Protocol):
    """Persistence operations required by :class:`AlertService`."""

    async def find_recent(
        self,
        room_id: UUID,
        alert_type: str,
        since: datetime,
    ) -> Sequence[AlertLike]:
        """Unresolved alerts of ``alert_type`` created at/after ``since``."""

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
    ) -> AlertLike:
        """Persist a new alert."""

    async def update_members(self, alert_id: UUID, member_ids: list[UUID]) -> None:
        """Replace the merged member set on an existing alert."""


class NotificationDispatcher(Protocol):
    """Push-notification seam (FCM arrives later)."""

    async def dispatch(self, notification: AlertNotification) -> None:
        """Deliver one notification."""


@dataclass(frozen=True, slots=True)
class AlertNotification:
    """Provider-neutral payload handed to a dispatcher."""

    alert_id: UUID
    room_id: UUID
    type: str
    member_ids: tuple[UUID, ...]
    triggering_member_id: UUID
    latitude: float
    longitude: float
    created_at: datetime
    aggregated: bool


@dataclass(frozen=True, slots=True)
class AlertDispatchResult:
    """Outcome of one idle-alert submission."""

    alert: AlertLike | None
    created: bool
    merged: bool
    deduped: bool
    notification: AlertNotification | None = None


class LoggingNotificationDispatcher:
    """Default dispatcher: structured log line instead of a push."""

    async def dispatch(self, notification: AlertNotification) -> None:
        logger.info(
            "alert dispatch type=%s room=%s alert=%s members=%s aggregated=%s",
            notification.type,
            notification.room_id,
            notification.alert_id,
            ",".join(str(member_id) for member_id in notification.member_ids),
            notification.aggregated,
        )


class AlertService:
    """Turns an :class:`IdleAlert` into one deduplicated, aggregated alert."""

    def __init__(
        self,
        store: AlertStore,
        dispatcher: NotificationDispatcher,
        *,
        dedupe_window_seconds: float,
        cluster_radius_meters: float,
    ) -> None:
        self._store = store
        self._dispatcher = dispatcher
        self._dedupe_window_seconds = dedupe_window_seconds
        self._cluster_radius_meters = cluster_radius_meters

    async def handle_idle_alert(
        self,
        room_id: UUID,
        alert: IdleAlert,
        *,
        now: datetime | None = None,
        notify: bool = True,
    ) -> AlertDispatchResult:
        """Dedupe, aggregate, persist, and optionally dispatch one idle alert.

        * If the same member already has an unresolved idle alert inside the
          dedupe window, nothing is written or sent.
        * If another unresolved alert is within ``cluster_radius_meters``, the
          member is merged into that alert (one alert for a group breakdown).
        * Otherwise a new alert row is created.

        ``notify=False`` lets the orchestrator commit first and dispatch the
        returned notification off the request path (Phase 5, AD-6).
        """
        current = now or datetime.now(UTC)
        since = current.timestamp() - self._dedupe_window_seconds
        recent = await self._store.find_recent(
            room_id,
            "idle",
            datetime.fromtimestamp(since, tz=UTC),
        )

        for existing in recent:
            if alert.member_id in existing.member_ids:
                return AlertDispatchResult(
                    alert=existing,
                    created=False,
                    merged=False,
                    deduped=True,
                )

        cluster = self._nearest_cluster(recent, alert)
        if cluster is not None:
            merged_members = [*cluster.member_ids, alert.member_id]
            await self._store.update_members(cluster.id, merged_members)
            notification = AlertNotification(
                alert_id=cluster.id,
                room_id=cluster.room_id,
                type=cluster.type,
                member_ids=tuple(merged_members),
                triggering_member_id=alert.member_id,
                latitude=cluster.latitude or alert.latitude,
                longitude=cluster.longitude or alert.longitude,
                created_at=cluster.created_at,
                aggregated=True,
            )
            if notify:
                await self._dispatcher.dispatch(notification)
            return AlertDispatchResult(
                alert=cluster,
                created=False,
                merged=True,
                deduped=False,
                notification=notification,
            )

        created = await self._store.create(
            room_id=room_id,
            member_id=alert.member_id,
            alert_type="idle",
            latitude=alert.latitude,
            longitude=alert.longitude,
            member_ids=[alert.member_id],
            created_at=current,
        )
        notification = AlertNotification(
            alert_id=created.id,
            room_id=created.room_id,
            type=created.type,
            member_ids=tuple(created.member_ids),
            triggering_member_id=alert.member_id,
            latitude=alert.latitude,
            longitude=alert.longitude,
            created_at=created.created_at,
            aggregated=False,
        )
        if notify:
            await self._dispatcher.dispatch(notification)
        return AlertDispatchResult(
            alert=created,
            created=True,
            merged=False,
            deduped=False,
            notification=notification,
        )

    def _nearest_cluster(
        self,
        alerts: Sequence[AlertLike],
        candidate: IdleAlert,
    ) -> AlertLike | None:
        """Return the closest alert inside the cluster radius, if any."""
        nearest: AlertLike | None = None
        nearest_distance = self._cluster_radius_meters

        for existing in alerts:
            if existing.latitude is None or existing.longitude is None:
                continue
            distance = haversine_meters(
                existing.latitude,
                existing.longitude,
                candidate.latitude,
                candidate.longitude,
            )
            if distance <= nearest_distance:
                nearest = existing
                nearest_distance = distance
        return nearest
