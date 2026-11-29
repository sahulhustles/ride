"""One-tap status broadcasts with server-side expiry."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ForbiddenError
from app.core.principal import GuestPrincipal, Principal
from app.core.time import utcnow
from app.models.member import Member
from app.repositories.member import MemberRepository
from app.repositories.status_event import StatusEventRepository
from app.schemas.status import StatusCreateRequest, StatusResponse
from app.services.access import ensure_room_open, get_accessible_room, get_room_or_404


class StatusService:
    """Send and read status signals inside a room."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._members = MemberRepository(session)
        self._statuses = StatusEventRepository(session)

    async def send_status(
        self,
        room_id: UUID,
        principal: Principal,
        payload: StatusCreateRequest,
    ) -> StatusResponse:
        """Broadcast a status that auto-expires after the configured TTL."""
        room = await get_room_or_404(self._session, room_id)
        if isinstance(principal, GuestPrincipal) and principal.room_id != room_id:
            raise ForbiddenError(
                "guest token is scoped to another room",
                code="room_scope_mismatch",
            )
        ensure_room_open(room)

        member = await self._resolve_member(room_id, principal)
        now = utcnow()
        event = await self._statuses.create(
            room_id=room_id,
            member_id=member.id,
            type=payload.type,
            sent_at=now,
            expires_at=now + timedelta(minutes=self._settings.status_default_ttl_minutes),
        )
        await self._session.commit()
        return StatusResponse.model_validate(event)

    async def list_active_statuses(
        self,
        room_id: UUID,
        principal: Principal,
    ) -> list[StatusResponse]:
        """Return statuses whose ``expires_at`` is still in the future."""
        await get_accessible_room(self._session, room_id, principal)
        events = await self._statuses.list_active(room_id, utcnow())
        return [StatusResponse.model_validate(event) for event in events]

    async def _resolve_member(self, room_id: UUID, principal: Principal) -> Member:
        if isinstance(principal, GuestPrincipal):
            member = await self._members.get_by_id(principal.member_id)
        else:
            member = await self._members.get_by_room_and_user(room_id, principal.user_id)

        if member is None or member.room_id != room_id:
            raise ForbiddenError("you are not a member of this room", code="not_a_member")
        return member
