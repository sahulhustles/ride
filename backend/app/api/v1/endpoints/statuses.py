"""One-tap status endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, status

from app.api.v1.endpoints.responses import (
    AUTH_ERRORS,
    CONFLICT,
    NOT_FOUND,
    VALIDATION_ERROR,
    ResponseMap,
)
from app.core.deps import DbSessionDep, PrincipalDep, SettingsDep
from app.schemas.status import StatusCreateRequest, StatusResponse
from app.services.status import StatusService

router = APIRouter(tags=["statuses"])

_SEND_ERRORS: ResponseMap = {
    **AUTH_ERRORS,
    **NOT_FOUND,
    **CONFLICT,
    **VALIDATION_ERROR,
}
_READ_ERRORS: ResponseMap = {**AUTH_ERRORS, **NOT_FOUND, **VALIDATION_ERROR}


@router.post(
    "/rooms/{room_id}/statuses",
    response_model=StatusResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_SEND_ERRORS,
    summary="Send a status signal",
)
async def send_status(
    room_id: UUID,
    payload: StatusCreateRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> StatusResponse:
    """Broadcast ``stuck``/``wait``/``coffee``/``restroom`` with server-set expiry."""
    return await StatusService(db, settings).send_status(room_id, principal, payload)


@router.get(
    "/rooms/{room_id}/statuses",
    response_model=list[StatusResponse],
    responses=_READ_ERRORS,
    summary="List active statuses",
)
async def list_statuses(
    room_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> list[StatusResponse]:
    """Return statuses that have not yet expired."""
    return await StatusService(db, settings).list_active_statuses(room_id, principal)
