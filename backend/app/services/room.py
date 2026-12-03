"""Room lifecycle: create, join, read, close (AD-3)."""

from __future__ import annotations

import secrets
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.constants import ROLE_ORGANIZER
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.principal import GuestPrincipal, Principal, UserPrincipal
from app.core.time import utcnow
from app.repositories.member import MemberRepository
from app.repositories.room import RoomRepository
from app.schemas.member import MemberResponse
from app.schemas.principal import PrincipalResponse
from app.schemas.room import (
    JoinRequest,
    JoinRoomResponse,
    RoomCreateRequest,
    RoomResponse,
)
from app.services.access import ensure_room_open, get_accessible_room, get_room_or_404
from app.services.auth import AuthService

_INVITE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_INVITE_LENGTH = 8


def generate_invite_code() -> str:
    """Generate an unambiguous, URL-safe invite code."""
    return "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(_INVITE_LENGTH))


class RoomService:
    """Create and manage ephemeral rooms and their membership."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        auth: AuthService | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._rooms = RoomRepository(session)
        self._members = MemberRepository(session)
        self._auth = auth or AuthService(session, settings)

    async def create_room(
        self,
        organizer: UserPrincipal,
        payload: RoomCreateRequest,
    ) -> RoomResponse:
        """Create a room, TTL-scoped, with the organizer as its first member.

        The organizer gets a real ``Member`` row linked to their account
        (``user_id`` set, ``role="organizer"``), so they are a first-class room
        participant: they appear in ``GET /rooms/{id}/members`` and can broadcast
        statuses through the same member path as everyone else.
        """
        ttl_hours = payload.default_ttl_hours or self._settings.room_default_ttl_hours
        now = utcnow()

        room = await self._rooms.create(
            code=await self._allocate_code(),
            organizer_id=organizer.user_id,
            title=payload.title,
            default_ttl_hours=ttl_hours,
            expires_at=now + timedelta(hours=ttl_hours),
        )
        await self._members.create(
            room_id=room.id,
            user_id=organizer.user_id,
            display_name=organizer.display_name,
            role=ROLE_ORGANIZER,
        )
        await self._session.commit()
        return self._room_response(room)

    async def join_room(self, code: str, payload: JoinRequest) -> JoinRoomResponse:
        """Join by invite code and receive a room-scoped guest token (no signup)."""
        room = await self._rooms.get_by_code(code)
        if room is None:
            raise NotFoundError("room not found", code="room_not_found")
        ensure_room_open(room)

        guest_id = uuid4()
        member = await self._members.create(
            room_id=room.id,
            guest_id=guest_id,
            display_name=payload.display_name,
        )
        issued = self._auth.issue_guest_token(member, room)
        principal = GuestPrincipal(
            member_id=member.id,
            guest_id=guest_id,
            room_id=room.id,
            display_name=member.display_name,
            role=member.role,
        )
        await self._session.commit()

        return JoinRoomResponse(
            access_token=issued.access_token,
            expires_in=issued.expires_in,
            principal=PrincipalResponse.from_principal(principal),
            member=MemberResponse.model_validate(member),
            room=self._room_response(room),
        )

    async def get_room(self, room_id: UUID, principal: Principal) -> RoomResponse:
        """Read a room the principal may access."""
        room = await get_accessible_room(self._session, room_id, principal)
        return self._room_response(room)

    async def list_members(self, room_id: UUID, principal: Principal) -> list[MemberResponse]:
        """List the riders in a room."""
        await get_accessible_room(self._session, room_id, principal)
        members = await self._members.list_by_room(room_id)
        return [MemberResponse.model_validate(member) for member in members]

    async def close_room(self, room_id: UUID, organizer: UserPrincipal) -> RoomResponse:
        """Close a room and wipe its location data (privacy)."""
        room = await get_room_or_404(self._session, room_id)
        if room.organizer_id != organizer.user_id:
            raise ForbiddenError(
                "only the organizer can close this room", code="organizer_required"
            )
        if room.closed_at is not None:
            raise ConflictError("room is already closed", code="room_already_closed")

        room.closed_at = utcnow()
        await self._rooms.wipe_location_data(room.id)
        await self._rooms.wipe_device_tokens(room.id)
        await self._session.commit()
        return self._room_response(room)

    def _room_response(self, room: object) -> RoomResponse:
        """Serialise a room and attach its public invite link (AD-10)."""
        response = RoomResponse.model_validate(room)
        return response.model_copy(update={"invite_url": self._settings.invite_url(response.code)})

    async def _allocate_code(self) -> str:
        for _ in range(10):
            code = generate_invite_code()
            if not await self._rooms.code_exists(code):
                return code
        raise RuntimeError("could not allocate a unique room code")
