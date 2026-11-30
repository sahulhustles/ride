"""Organizer-controlled leader/sweeper role assignment (Phase 4)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ForbiddenError, NotFoundError
from app.core.principal import UserPrincipal
from app.repositories.member import MemberRepository
from app.schemas.member import MemberResponse, RoleUpdateRequest
from app.services.access import ensure_room_open, get_room_or_404


class RoleService:
    """Assigns leadership roles inside a room."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._members = MemberRepository(session)

    async def assign_role(
        self,
        room_id: UUID,
        member_id: UUID,
        payload: RoleUpdateRequest,
        organizer: UserPrincipal,
    ) -> MemberResponse:
        """Organizer-only: set a member to ``leader``, ``sweeper``, or ``member``."""
        room = await get_room_or_404(self._session, room_id)
        if room.organizer_id != organizer.user_id:
            raise ForbiddenError("only the organizer can assign roles", code="organizer_required")
        ensure_room_open(room)

        member = await self._members.get_by_room_and_id(room_id, member_id)
        if member is None:
            raise NotFoundError("member not found", code="member_not_found")
        if member.role == "organizer":
            raise ForbiddenError(
                "the organizer role cannot be reassigned",
                code="organizer_role_immutable",
            )

        updated = await self._members.update_role(member, payload.role)
        await self._session.commit()
        return MemberResponse.model_validate(updated)
