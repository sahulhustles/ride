"""Device token persistence (Phase 5, AD-6/AD-9)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.device_token import DeviceToken
from app.models.member import Member


@dataclass(frozen=True, slots=True)
class DeviceTokenRecipient:
    """A push token plus the member it belongs to."""

    member_id: UUID
    token: str


class DeviceTokenRepository:
    """All queries touching ``device_tokens``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(
        self,
        *,
        member_id: UUID,
        token: str,
        platform: str,
        seen_at: datetime,
    ) -> DeviceToken:
        """Insert a token or refresh its platform/last_seen_at on re-registration."""
        statement = (
            pg_insert(DeviceToken)
            .values(
                member_id=member_id,
                token=token,
                platform=platform,
                last_seen_at=seen_at,
            )
            .on_conflict_do_update(
                constraint="uq_device_tokens_member_token",
                set_={"platform": platform, "last_seen_at": seen_at},
            )
            .returning(DeviceToken)
        )
        result = await self._session.execute(statement)
        return result.scalar_one()

    async def get_for_member(self, member_id: UUID, device_id: UUID) -> DeviceToken | None:
        result = await self._session.execute(
            select(DeviceToken).where(
                DeviceToken.member_id == member_id,
                DeviceToken.id == device_id,
            )
        )
        return result.scalar_one_or_none()

    async def delete(self, device: DeviceToken) -> None:
        await self._session.delete(device)
        await self._session.flush()

    async def delete_by_tokens(self, tokens: Sequence[str]) -> int:
        """Delete rows for invalid FCM tokens; returns the number removed."""
        if not tokens:
            return 0
        result = await self._session.execute(
            delete(DeviceToken).where(DeviceToken.token.in_(list(tokens)))
        )
        return cast("CursorResult[Any]", result).rowcount or 0

    async def list_recipients(
        self,
        room_id: UUID,
        *,
        exclude_member_ids: Sequence[UUID] = (),
    ) -> list[DeviceTokenRecipient]:
        """Tokens for room members, excluding triggering/connected members."""
        statement = (
            select(DeviceToken.member_id, DeviceToken.token)
            .join(Member, Member.id == DeviceToken.member_id)
            .where(Member.room_id == room_id)
            .order_by(DeviceToken.member_id, DeviceToken.id)
        )
        if exclude_member_ids:
            statement = statement.where(DeviceToken.member_id.not_in(list(exclude_member_ids)))
        result = await self._session.execute(statement)
        return [
            DeviceTokenRecipient(member_id=row.member_id, token=row.token) for row in result.all()
        ]
