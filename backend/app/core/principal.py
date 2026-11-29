"""Principal abstraction for authenticated callers (AD-1).

Organizers authenticate with a user JWT; riders join through an invite link and get a
room-scoped guest JWT. Endpoints depend on the unified ``Principal`` union so they never
branch on token internals.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

PrincipalKind = Literal["user", "guest"]


@dataclass(frozen=True, slots=True)
class UserPrincipal:
    """A registered organizer account."""

    user_id: UUID
    email: str
    display_name: str
    kind: Literal["user"] = "user"


@dataclass(frozen=True, slots=True)
class GuestPrincipal:
    """A room-scoped guest member (no account)."""

    member_id: UUID
    guest_id: UUID
    room_id: UUID
    display_name: str
    role: str
    kind: Literal["guest"] = "guest"


Principal = UserPrincipal | GuestPrincipal
