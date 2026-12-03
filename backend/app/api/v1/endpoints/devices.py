"""Push device token endpoints (Phase 5, AD-9)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Response, status

from app.api.v1.endpoints.responses import (
    AUTH_ERRORS,
    CONFLICT,
    NOT_FOUND,
    VALIDATION_ERROR,
    ResponseMap,
)
from app.core.deps import DbSessionDep, PrincipalDep, SettingsDep
from app.schemas.device import DeviceTokenRegisterRequest, DeviceTokenResponse
from app.services.devices import DeviceService

router = APIRouter(prefix="/rooms", tags=["devices"])

_DEVICE_ERRORS: ResponseMap = {
    **AUTH_ERRORS,
    **NOT_FOUND,
    **CONFLICT,
    **VALIDATION_ERROR,
}


@router.post(
    "/{room_id}/devices",
    response_model=DeviceTokenResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_DEVICE_ERRORS,
    summary="Register or refresh a push token",
)
async def register_device(
    room_id: UUID,
    payload: DeviceTokenRegisterRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> DeviceTokenResponse:
    """Member-only: upsert the caller's FCM/APNs token for this room."""
    return await DeviceService(db, settings).register(room_id, principal, payload)


@router.delete(
    "/{room_id}/devices/{device_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_DEVICE_ERRORS,
    summary="Delete a push token",
)
async def delete_device(
    room_id: UUID,
    device_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> Response:
    """Member-only: remove one of the caller's device tokens."""
    await DeviceService(db, settings).unregister(room_id, device_id, principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
