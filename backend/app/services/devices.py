"""Device token registration (Phase 5, AD-9)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.core.principal import Principal
from app.core.time import utcnow
from app.repositories.device_token import DeviceTokenRepository
from app.schemas.device import DeviceTokenRegisterRequest, DeviceTokenResponse
from app.services.access import (
    ensure_room_open,
    get_accessible_room,
    get_member_for_principal,
)


class DeviceService:
    """Registers and removes push tokens for room members."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._devices = DeviceTokenRepository(session)

    async def register(
        self,
        room_id: UUID,
        principal: Principal,
        payload: DeviceTokenRegisterRequest,
    ) -> DeviceTokenResponse:
        """Member-only: upsert ``(member_id, token)`` and refresh ``last_seen_at``."""
        room = await get_accessible_room(self._session, room_id, principal)
        ensure_room_open(room)
        member = await get_member_for_principal(self._session, room_id, principal)

        token = await self._devices.upsert(
            member_id=member.id,
            token=payload.token,
            platform=payload.platform,
            seen_at=utcnow(),
        )
        await self._session.commit()
        return DeviceTokenResponse.model_validate(token)

    async def unregister(
        self,
        room_id: UUID,
        device_id: UUID,
        principal: Principal,
    ) -> None:
        """Member-only: delete one of the caller's own device tokens."""
        room = await get_accessible_room(self._session, room_id, principal)
        ensure_room_open(room)
        member = await get_member_for_principal(self._session, room_id, principal)

        device = await self._devices.get_for_member(member.id, device_id)
        if device is None:
            raise NotFoundError("device token not found", code="device_token_not_found")
        await self._devices.delete(device)
        await self._session.commit()
