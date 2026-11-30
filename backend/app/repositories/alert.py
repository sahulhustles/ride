"""Alert persistence."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.alert import Alert


class AlertRepository:
    """All queries touching ``alerts`` (implements ``domain.alerts.AlertStore``)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find_recent(
        self,
        room_id: UUID,
        alert_type: str,
        since: datetime,
    ) -> Sequence[Alert]:
        result = await self._session.execute(
            select(Alert)
            .where(
                Alert.room_id == room_id,
                Alert.type == alert_type,
                Alert.created_at >= since,
                Alert.resolved_at.is_(None),
            )
            .order_by(Alert.created_at.desc(), Alert.id)
        )
        return result.scalars().all()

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
    ) -> Alert:
        alert = Alert(
            room_id=room_id,
            member_id=member_id,
            type=alert_type,
            latitude=latitude,
            longitude=longitude,
            member_ids=member_ids,
            created_at=created_at,
        )
        self._session.add(alert)
        await self._session.flush()
        return alert

    async def update_members(self, alert_id: UUID, member_ids: list[UUID]) -> None:
        alert = await self._session.get(Alert, alert_id)
        if alert is not None:
            alert.member_ids = member_ids
            await self._session.flush()

    async def list_for_room(self, room_id: UUID) -> Sequence[Alert]:
        result = await self._session.execute(
            select(Alert)
            .where(Alert.room_id == room_id)
            .order_by(Alert.created_at.desc(), Alert.id)
        )
        return result.scalars().all()
