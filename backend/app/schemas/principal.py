"""Response schema for the unified user/guest principal (AD-1)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.core.principal import GuestPrincipal, Principal, UserPrincipal


class PrincipalResponse(BaseModel):
    """Who the caller is — without exposing token internals or secrets."""

    type: Literal["user", "guest"]
    id: UUID
    display_name: str
    email: str | None = None
    room_id: UUID | None = None
    member_id: UUID | None = None
    role: str | None = None

    @classmethod
    def from_principal(cls, principal: Principal) -> PrincipalResponse:
        """Map a runtime principal onto the API representation."""
        if isinstance(principal, UserPrincipal):
            return cls(
                type="user",
                id=principal.user_id,
                display_name=principal.display_name,
                email=principal.email,
            )
        if isinstance(principal, GuestPrincipal):
            return cls(
                type="guest",
                id=principal.guest_id,
                display_name=principal.display_name,
                room_id=principal.room_id,
                member_id=principal.member_id,
                role=principal.role,
            )
        raise TypeError(f"unsupported principal: {type(principal)!r}")
