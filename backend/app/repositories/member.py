"""Member persistence."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import ROLE_MEMBER, Role
from app.models.member import Member


class MemberRepository:
    """All queries touching ``members``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        room_id: UUID,
        display_name: str,
        user_id: UUID | None = None,
        guest_id: UUID | None = None,
        role: Role = ROLE_MEMBER,
    ) -> Member:
        member = Member(
            room_id=room_id,
            user_id=user_id,
            guest_id=guest_id,
            display_name=display_name,
            role=role,
        )
        self._session.add(member)
        await self._session.flush()
        return member

    async def get_by_id(self, member_id: UUID) -> Member | None:
        return await self._session.get(Member, member_id)

    async def get_by_room_and_user(self, room_id: UUID, user_id: UUID) -> Member | None:
        result = await self._session.execute(
            select(Member).where(Member.room_id == room_id, Member.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_by_room_and_guest(self, room_id: UUID, guest_id: UUID) -> Member | None:
        result = await self._session.execute(
            select(Member).where(Member.room_id == room_id, Member.guest_id == guest_id)
        )
        return result.scalar_one_or_none()

    async def list_by_room(self, room_id: UUID) -> Sequence[Member]:
        result = await self._session.execute(
            select(Member).where(Member.room_id == room_id).order_by(Member.joined_at, Member.id)
        )
        return result.scalars().all()

    async def get_by_room_and_id(self, room_id: UUID, member_id: UUID) -> Member | None:
        result = await self._session.execute(
            select(Member).where(Member.room_id == room_id, Member.id == member_id)
        )
        return result.scalar_one_or_none()

    async def update_role(self, member: Member, role: Role) -> Member:
        member.role = role
        await self._session.flush()
        return member
