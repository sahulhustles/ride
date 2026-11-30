"""Shared room access rules used by room and status services."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.principal import GuestPrincipal, Principal, UserPrincipal
from app.core.time import utcnow
from app.models.member import Member
from app.models.room import Room
from app.repositories.member import MemberRepository
from app.repositories.room import RoomRepository


async def get_room_or_404(session: AsyncSession, room_id: UUID) -> Room:
    """Load a room or raise a typed 404."""
    room = await RoomRepository(session).get_by_id(room_id)
    if room is None:
        raise NotFoundError("room not found", code="room_not_found")
    return room


def ensure_room_open(room: Room) -> None:
    """Reject interactions with closed or TTL-expired rooms (AD-3)."""
    if room.closed_at is not None:
        raise ConflictError("room is closed", code="room_closed")
    if room.expires_at <= utcnow():
        raise ConflictError("room has expired", code="room_expired")


async def get_accessible_room(
    session: AsyncSession,
    room_id: UUID,
    principal: Principal,
) -> Room:
    """Return the room if the principal may read it, else raise 403.

    Organizers always see their own rooms; other users must have a member row; guests are
    confined to the room their token was issued for (AD-1).
    """
    room = await get_room_or_404(session, room_id)

    if isinstance(principal, GuestPrincipal):
        if principal.room_id != room_id:
            raise ForbiddenError(
                "guest token is scoped to another room",
                code="room_scope_mismatch",
            )
        return room

    if isinstance(principal, UserPrincipal) and room.organizer_id == principal.user_id:
        return room

    member = await MemberRepository(session).get_by_room_and_user(room_id, principal.user_id)
    if member is None:
        raise ForbiddenError("you do not have access to this room", code="room_access_denied")
    return room


async def get_member_for_principal(
    session: AsyncSession,
    room_id: UUID,
    principal: Principal,
) -> Member:
    """Resolve the caller's ``Member`` row in ``room_id`` (403 when absent)."""
    members = MemberRepository(session)
    if isinstance(principal, GuestPrincipal):
        if principal.room_id != room_id:
            raise ForbiddenError(
                "guest token is scoped to another room",
                code="room_scope_mismatch",
            )
        member = await members.get_by_id(principal.member_id)
    else:
        member = await members.get_by_room_and_user(room_id, principal.user_id)

    if member is None or member.room_id != room_id:
        raise ForbiddenError("you are not a member of this room", code="not_a_member")
    return member
