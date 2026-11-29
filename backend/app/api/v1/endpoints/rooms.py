"""Room lifecycle endpoints."""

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
from app.core.deps import DbSessionDep, PrincipalDep, SettingsDep, UserPrincipalDep
from app.schemas.member import MemberResponse
from app.schemas.room import RoomCreateRequest, RoomResponse
from app.services.room import RoomService

router = APIRouter(prefix="/rooms", tags=["rooms"])

_READ_ERRORS: ResponseMap = {**AUTH_ERRORS, **NOT_FOUND, **VALIDATION_ERROR}
_WRITE_ERRORS: ResponseMap = {
    **AUTH_ERRORS,
    **NOT_FOUND,
    **CONFLICT,
    **VALIDATION_ERROR,
}


@router.post(
    "",
    response_model=RoomResponse,
    status_code=status.HTTP_201_CREATED,
    responses={**AUTH_ERRORS, **VALIDATION_ERROR},
    summary="Create a room",
)
async def create_room(
    payload: RoomCreateRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    organizer: UserPrincipalDep,
) -> RoomResponse:
    """Create a TTL-scoped room; the organizer becomes its first member."""
    return await RoomService(db, settings).create_room(organizer, payload)


@router.get(
    "/{room_id}",
    response_model=RoomResponse,
    responses=_READ_ERRORS,
    summary="Get a room",
)
async def get_room(
    room_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> RoomResponse:
    """Read a room the caller belongs to."""
    return await RoomService(db, settings).get_room(room_id, principal)


@router.get(
    "/{room_id}/members",
    response_model=list[MemberResponse],
    responses=_READ_ERRORS,
    summary="List room members",
)
async def list_members(
    room_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> list[MemberResponse]:
    """List everyone currently in the room."""
    return await RoomService(db, settings).list_members(room_id, principal)


@router.delete(
    "/{room_id}",
    response_model=RoomResponse,
    responses=_WRITE_ERRORS,
    summary="Close a room and wipe location data",
)
async def close_room(
    room_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    organizer: UserPrincipalDep,
) -> RoomResponse:
    """Organizer-only: close the room and delete all of its location samples."""
    return await RoomService(db, settings).close_room(room_id, organizer)
