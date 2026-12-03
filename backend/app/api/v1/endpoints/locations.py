"""Offline store-and-forward batch upload (Phase 4)."""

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
from app.core.deps import (
    AlertDispatcherDep,
    DbSessionDep,
    PrincipalDep,
    PubSubDep,
    SettingsDep,
)
from app.schemas.location import (
    LatestLocationEntry,
    LocationBatchItem,
    LocationBatchResponse,
)
from app.services.location import LocationService

router = APIRouter(prefix="/rooms", tags=["locations"])

_LOCATION_ERRORS: ResponseMap = {
    **AUTH_ERRORS,
    **NOT_FOUND,
    **CONFLICT,
    **VALIDATION_ERROR,
}


@router.post(
    "/{room_id}/locations/batch",
    response_model=LocationBatchResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_LOCATION_ERRORS,
    summary="Upload queued location samples",
)
async def ingest_locations_batch(
    room_id: UUID,
    payload: list[LocationBatchItem],
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    pubsub: PubSubDep,
    dispatcher: AlertDispatcherDep,
) -> LocationBatchResponse:
    """Store a member's offline queue; future timestamps are rejected."""
    return await LocationService(db, settings, dispatcher, pubsub).ingest_batch(
        room_id, principal, payload
    )


@router.get(
    "/{room_id}/locations/latest",
    response_model=list[LatestLocationEntry],
    responses=_LOCATION_ERRORS,
    summary="Last known position per member",
)
async def latest_locations(
    room_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> list[LatestLocationEntry]:
    """One newest sample per member; members with no samples are omitted."""
    return await LocationService(db, settings).latest_locations(room_id, principal)
