"""Location sample persistence."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.models.location_sample import LocationSample
from app.models.member import Member


@dataclass(frozen=True, slots=True)
class NewLocationSample:
    """Validated input for a batch insert (offline store-and-forward)."""

    latitude: float
    longitude: float
    motion_state: str
    recorded_at: datetime
    accuracy_m: float | None = None
    heading: float | None = None


@dataclass(frozen=True, slots=True)
class LatestLocationRow:
    """The newest sample per member, joined with member display data."""

    member_id: UUID
    display_name: str
    role: str
    latitude: float
    longitude: float
    motion_state: str
    accuracy_m: float | None
    heading: float | None
    recorded_at: datetime
    received_at: datetime


class LocationSampleRepository:
    """All queries touching ``location_samples``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        member_id: UUID,
        latitude: float,
        longitude: float,
        motion_state: str,
        recorded_at: datetime,
        accuracy_m: float | None = None,
        heading: float | None = None,
        received_at: datetime | None = None,
    ) -> LocationSample:
        sample = LocationSample(
            member_id=member_id,
            latitude=latitude,
            longitude=longitude,
            motion_state=motion_state,
            recorded_at=recorded_at,
            accuracy_m=accuracy_m,
            heading=heading,
            received_at=received_at or utcnow(),
        )
        self._session.add(sample)
        await self._session.flush()
        return sample

    async def create_many(
        self,
        *,
        member_id: UUID,
        samples: Sequence[NewLocationSample],
        received_at: datetime,
    ) -> list[LocationSample]:
        """Insert a validated batch in one flush (order preserved)."""
        rows = [
            LocationSample(
                member_id=member_id,
                latitude=sample.latitude,
                longitude=sample.longitude,
                motion_state=sample.motion_state,
                recorded_at=sample.recorded_at,
                accuracy_m=sample.accuracy_m,
                heading=sample.heading,
                received_at=received_at,
            )
            for sample in samples
        ]
        self._session.add_all(rows)
        await self._session.flush()
        return rows

    async def trim_for_member(self, member_id: UUID, keep: int) -> int:
        """Delete all but the newest ``keep`` samples for a member.

        Returns the number of rows removed.
        """
        newest_ids = (
            select(LocationSample.id)
            .where(LocationSample.member_id == member_id)
            .order_by(LocationSample.id.desc())
            .limit(keep)
        )
        result = await self._session.execute(
            delete(LocationSample).where(
                LocationSample.member_id == member_id,
                LocationSample.id.not_in(newest_ids),
            )
        )
        return cast("CursorResult[Any]", result).rowcount or 0

    async def list_for_member(self, member_id: UUID, *, limit: int = 100) -> list[LocationSample]:
        """Return a member's newest samples, newest first."""
        result = await self._session.execute(
            select(LocationSample)
            .where(LocationSample.member_id == member_id)
            .order_by(LocationSample.id.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_recent_ascending(
        self, member_id: UUID, *, limit: int = 100
    ) -> list[LocationSample]:
        """Return the newest ``limit`` samples in chronological order.

        Idle detection walks history forwards, so the query fetches newest-first
        with a limit and reverses the result rather than loading all history.
        """
        newest = await self.list_for_member(member_id, limit=limit)
        return list(reversed(newest))

    async def latest_for_room(self, room_id: UUID) -> list[LatestLocationRow]:
        """One newest sample per member (members with no samples are absent).

        ``DISTINCT ON`` picks the row with the greatest ``recorded_at`` for each
        member, so out-of-order batch uploads still resolve to the true newest
        device position. The ``id DESC`` tie-break keeps equal timestamps stable.
        """
        statement = (
            select(
                LocationSample.member_id,
                Member.display_name,
                Member.role,
                LocationSample.latitude,
                LocationSample.longitude,
                LocationSample.motion_state,
                LocationSample.accuracy_m,
                LocationSample.heading,
                LocationSample.recorded_at,
                LocationSample.received_at,
            )
            .join(Member, Member.id == LocationSample.member_id)
            .where(Member.room_id == room_id)
            .order_by(
                LocationSample.member_id,
                LocationSample.recorded_at.desc(),
                LocationSample.id.desc(),
            )
        )
        statement._distinct_on = (LocationSample.member_id,)  # type: ignore[assignment]
        result = await self._session.execute(statement)
        return [
            LatestLocationRow(
                member_id=row.member_id,
                display_name=row.display_name,
                role=row.role,
                latitude=row.latitude,
                longitude=row.longitude,
                motion_state=row.motion_state,
                accuracy_m=row.accuracy_m,
                heading=row.heading,
                recorded_at=row.recorded_at,
                received_at=row.received_at,
            )
            for row in result.all()
        ]
