"""Status event persistence."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import StatusType
from app.models.status_event import StatusEvent


class StatusEventRepository:
    """All queries touching ``status_events``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        room_id: UUID,
        member_id: UUID,
        type: StatusType,
        sent_at: datetime,
        expires_at: datetime,
    ) -> StatusEvent:
        event = StatusEvent(
            room_id=room_id,
            member_id=member_id,
            type=type,
            sent_at=sent_at,
            expires_at=expires_at,
        )
        self._session.add(event)
        await self._session.flush()
        return event

    async def list_active(self, room_id: UUID, now: datetime) -> Sequence[StatusEvent]:
        result = await self._session.execute(
            select(StatusEvent)
            .where(StatusEvent.room_id == room_id, StatusEvent.expires_at > now)
            .order_by(StatusEvent.sent_at.desc(), StatusEvent.id)
        )
        return result.scalars().all()
