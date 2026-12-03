"""Offline store-and-forward ingestion (Phase 4).

A client that lost connectivity uploads its queued samples in one request. The
server validates timestamps, stores the batch with ``received_at = now()``, trims
history, and runs idle detection over the newly completed history.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import UnprocessableError
from app.core.principal import Principal
from app.core.time import utcnow
from app.domain.alerts import NotificationDispatcher
from app.realtime.pubsub import PubSubManager
from app.repositories.location_sample import LocationSampleRepository, NewLocationSample
from app.schemas.location import (
    LatestLocationEntry,
    LocationBatchItem,
    LocationBatchResponse,
)
from app.services.access import (
    ensure_room_open,
    get_accessible_room,
    get_member_for_principal,
    get_room_or_404,
)
from app.services.alerts import evaluate_idle_for_member


class LocationService:
    """Validates and stores batches of queued GPS samples."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        dispatcher: NotificationDispatcher | None = None,
        pubsub: PubSubManager | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._dispatcher = dispatcher
        self._pubsub = pubsub

    async def latest_locations(
        self,
        room_id: UUID,
        principal: Principal,
    ) -> list[LatestLocationEntry]:
        """Return one newest sample per member; members without samples are omitted.

        This endpoint is pure location data (AD-8): presence stays in
        ``GET /rooms/{id}/presence`` and clients fetch both in parallel.
        """
        room = await get_accessible_room(self._session, room_id, principal)
        ensure_room_open(room)
        rows = await LocationSampleRepository(self._session).latest_for_room(room_id)
        return [LatestLocationEntry.model_validate(row) for row in rows]

    async def ingest_batch(
        self,
        room_id: UUID,
        principal: Principal,
        items: list[LocationBatchItem],
    ) -> LocationBatchResponse:
        """Persist one member's queued samples (member-only endpoint)."""
        if not items:
            raise UnprocessableError("batch cannot be empty", code="empty_batch")
        if len(items) > self._settings.location_batch_max_size:
            raise UnprocessableError(
                f"batch exceeds {self._settings.location_batch_max_size} locations",
                code="batch_too_large",
            )

        await get_accessible_room(self._session, room_id, principal)
        room = await get_room_or_404(self._session, room_id)
        ensure_room_open(room)
        member = await get_member_for_principal(self._session, room_id, principal)

        now = utcnow()
        for item in items:
            if item.recorded_at > now:
                raise UnprocessableError(
                    "recorded_at cannot be in the future",
                    code="future_timestamp",
                )

        repository = LocationSampleRepository(self._session)
        await repository.create_many(
            member_id=member.id,
            samples=[
                NewLocationSample(
                    latitude=item.latitude,
                    longitude=item.longitude,
                    motion_state=item.motion_state,
                    recorded_at=item.recorded_at,
                    accuracy_m=item.accuracy_m,
                    heading=item.heading,
                )
                for item in items
            ],
            received_at=now,
        )
        await repository.trim_for_member(member.id, self._settings.location_history_limit)
        await evaluate_idle_for_member(
            self._session,
            room_id=room_id,
            member_id=member.id,
            settings=self._settings,
            dispatcher=self._dispatcher,
            pubsub=self._pubsub,
        )
        await self._session.commit()
        return LocationBatchResponse(accepted=len(items), received_at=now)
