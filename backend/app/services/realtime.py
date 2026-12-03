"""Realtime persistence for messages that arrive over WebSocket.

The WebSocket endpoint stays thin: it validates frames, delegates persistence to
this service, then publishes events to Redis for fan-out.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.time import utcnow
from app.domain.alerts import NotificationDispatcher
from app.models.status_event import StatusEvent
from app.realtime.pubsub import PubSubManager
from app.repositories.location_sample import LocationSampleRepository
from app.repositories.status_event import StatusEventRepository
from app.schemas.websocket import WebSocketLocationMessage, WebSocketStatusMessage
from app.services.access import ensure_room_open, get_room_or_404
from app.services.alerts import evaluate_idle_for_member


class RealtimeService:
    """Persists realtime location samples and status events."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        dispatcher: NotificationDispatcher | None = None,
        pubsub: PubSubManager | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._dispatcher = dispatcher
        self._pubsub = pubsub

    async def record_location(
        self,
        *,
        room_id: UUID,
        member_id: UUID,
        sample: WebSocketLocationMessage,
    ) -> None:
        """Store one GPS sample, enforce the history cap, and run idle detection."""
        async with self._session_factory() as session:
            samples = LocationSampleRepository(session)
            await samples.create(
                member_id=member_id,
                latitude=sample.latitude,
                longitude=sample.longitude,
                accuracy_m=sample.accuracy_m,
                heading=sample.heading,
                motion_state=sample.motion_state,
                recorded_at=sample.recorded_at,
            )
            await samples.trim_for_member(member_id, self._settings.location_history_limit)
            await evaluate_idle_for_member(
                session,
                room_id=room_id,
                member_id=member_id,
                settings=self._settings,
                dispatcher=self._dispatcher,
                pubsub=self._pubsub,
            )
            await session.commit()

    async def record_status(
        self,
        *,
        room_id: UUID,
        member_id: UUID,
        message: WebSocketStatusMessage,
    ) -> StatusEvent:
        """Create a status event, rejecting closed or expired rooms."""
        async with self._session_factory() as session:
            room = await get_room_or_404(session, room_id)
            ensure_room_open(room)

            now = utcnow()
            event = await StatusEventRepository(session).create(
                room_id=room_id,
                member_id=member_id,
                type=message.status_type,
                sent_at=now,
                expires_at=now + timedelta(minutes=self._settings.status_default_ttl_minutes),
            )
            await session.commit()
            return event
