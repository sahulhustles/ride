"""Room request/response models."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import TokenResponse
from app.schemas.common import DisplayName, RoomTitle
from app.schemas.member import MemberResponse


class RoomCreateRequest(BaseModel):
    """Create a room; TTL defaults to ``ROOM_DEFAULT_TTL_HOURS``."""

    title: RoomTitle
    default_ttl_hours: int | None = Field(default=None, ge=1, le=24 * 14)


class RoomResponse(BaseModel):
    """Room state as exposed by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    title: str
    organizer_id: UUID
    default_ttl_hours: int
    expires_at: datetime
    created_at: datetime
    closed_at: datetime | None
    # Derived from ``PUBLIC_BASE_URL`` when the service serialises the room; the
    # default only exists so ``model_validate`` accepts a bare ORM object.
    invite_url: str = Field(default="", description="Absolute invite link for this room")


class JoinRequest(BaseModel):
    """Join a room through its invite link — no account required."""

    display_name: DisplayName


class JoinRoomResponse(TokenResponse):
    """Join result: the guest JWT *in the body* plus the created member and room.

    A mobile client stores ``access_token`` from this JSON response and sends it as
    ``Authorization: Bearer <token>`` on every later call. Nothing is delivered through
    cookies or response headers.
    """

    member: MemberResponse
    room: RoomResponse
