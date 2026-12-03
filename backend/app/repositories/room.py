"""Room persistence, including the privacy wipe performed on close."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.device_token import DeviceToken
from app.models.location_sample import LocationSample
from app.models.member import Member
from app.models.room import Room


class RoomRepository:
    """All queries touching ``rooms``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, room_id: UUID) -> Room | None:
        return await self._session.get(Room, room_id)

    async def get_by_code(self, code: str) -> Room | None:
        result = await self._session.execute(select(Room).where(Room.code == code))
        return result.scalar_one_or_none()

    async def code_exists(self, code: str) -> bool:
        result = await self._session.execute(select(Room.id).where(Room.code == code))
        return result.scalar_one_or_none() is not None

    async def create(
        self,
        *,
        code: str,
        organizer_id: UUID,
        title: str,
        default_ttl_hours: int,
        expires_at: datetime,
    ) -> Room:
        room = Room(
            code=code,
            organizer_id=organizer_id,
            title=title,
            default_ttl_hours=default_ttl_hours,
            expires_at=expires_at,
        )
        self._session.add(room)
        await self._session.flush()
        return room

    async def wipe_location_data(self, room_id: UUID) -> None:
        """Delete every location sample belonging to the room (privacy on close)."""
        member_ids = select(Member.id).where(Member.room_id == room_id)
        await self._session.execute(
            delete(LocationSample).where(LocationSample.member_id.in_(member_ids))
        )

    async def wipe_device_tokens(self, room_id: UUID) -> None:
        """Delete every push token belonging to the room (AD-9)."""
        member_ids = select(Member.id).where(Member.room_id == room_id)
        await self._session.execute(
            delete(DeviceToken).where(DeviceToken.member_id.in_(member_ids))
        )

    async def list_expired(self, now: datetime) -> list[Room]:
        """Open rooms whose TTL has elapsed."""
        result = await self._session.execute(
            select(Room)
            .where(Room.closed_at.is_(None), Room.expires_at <= now)
            .order_by(Room.expires_at, Room.id)
        )
        return list(result.scalars().all())
