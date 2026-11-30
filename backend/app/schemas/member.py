"""Member response models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class RoleUpdateRequest(BaseModel):
    """Organizer-only role assignment (the organizer role is not assignable)."""

    role: Literal["leader", "sweeper", "member"]


class MemberResponse(BaseModel):
    """A rider inside a room (guest or registered user)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    room_id: UUID
    user_id: UUID | None
    guest_id: UUID | None
    display_name: str
    role: str
    joined_at: datetime
