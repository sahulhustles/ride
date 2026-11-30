"""GPX route import, progress, and gap endpoints (Phase 4, AD-4)."""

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
from app.schemas.route import (
    MemberProgress,
    RouteGap,
    RouteImportRequest,
    RouteResponse,
)
from app.services.routes import RouteService

router = APIRouter(prefix="/rooms", tags=["routes"])

_ROUTE_ERRORS: ResponseMap = {**AUTH_ERRORS, **NOT_FOUND, **VALIDATION_ERROR}


@router.post(
    "/{room_id}/routes",
    response_model=RouteResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_ROUTE_ERRORS,
    summary="Import a GPX route",
)
async def import_route(
    room_id: UUID,
    payload: RouteImportRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> RouteResponse:
    """Parse a GPX document and store it as a PostGIS LineString."""
    return await RouteService(db, settings).import_route(room_id, principal, payload)


@router.get(
    "/{room_id}/routes",
    response_model=list[RouteResponse],
    responses=_ROUTE_ERRORS,
    summary="List room routes",
)
async def list_routes(
    room_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> list[RouteResponse]:
    """List imported routes for the room."""
    return await RouteService(db, settings).list_routes(room_id, principal)


@router.get(
    "/{room_id}/routes/{route_id}/progress",
    response_model=list[MemberProgress],
    responses=_ROUTE_ERRORS,
    summary="Member progress along a route",
)
async def route_progress(
    room_id: UUID,
    route_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> list[MemberProgress]:
    """``ST_LineLocatePoint`` fraction for each member with a location."""
    return await RouteService(db, settings).progress(room_id, route_id, principal)


@router.get(
    "/{room_id}/routes/{route_id}/gaps",
    response_model=list[RouteGap],
    responses=_ROUTE_ERRORS,
    summary="Gaps between consecutive members",
)
async def route_gaps(
    room_id: UUID,
    route_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> list[RouteGap]:
    """Distance along the route between consecutive members, ordered by progress."""
    return await RouteService(db, settings).gaps(room_id, route_id, principal)
