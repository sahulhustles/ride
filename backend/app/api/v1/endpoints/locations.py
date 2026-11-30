"""Offline store-and-forward batch upload (Phase 4)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, status

from app.api.v1.endpoints.responses import (
    AUTH_ERRORS,
    NOT_FOUND,
    VALIDATION_ERROR,
    ResponseMap,
)
from app.core.deps import DbSessionDep, PrincipalDep, SettingsDep
from app.schemas.location import LocationBatchItem, LocationBatchResponse
from app.services.location import LocationService

router = APIRouter(prefix="/rooms", tags=["locations"])

_BATCH_ERRORS: ResponseMap = {**AUTH_ERRORS, **NOT_FOUND, **VALIDATION_ERROR}


@router.post(
    "/{room_id}/locations/batch",
    response_model=LocationBatchResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_BATCH_ERRORS,
    summary="Upload queued location samples",
)
async def ingest_locations_batch(
    room_id: UUID,
    payload: list[LocationBatchItem],
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> LocationBatchResponse:
    """Store a member's offline queue; future timestamps are rejected."""
    return await LocationService(db, settings).ingest_batch(room_id, principal, payload)
