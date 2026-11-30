"""GPX route import and progress/gap queries (Phase 4, AD-4)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import NotFoundError, UnprocessableError
from app.core.principal import Principal
from app.domain.routes import RouteParseError, parse_gpx, to_linestring_wkt
from app.repositories.route import RouteRepository
from app.schemas.route import (
    MemberProgress,
    RouteGap,
    RouteImportRequest,
    RouteResponse,
)
from app.services.access import get_accessible_room


class RouteService:
    """Imports routes and answers route-relative questions."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._routes = RouteRepository(session)

    async def import_route(
        self,
        room_id: UUID,
        principal: Principal,
        payload: RouteImportRequest,
    ) -> RouteResponse:
        """Parse a GPX document and store it as a PostGIS ``LineString``."""
        await get_accessible_room(self._session, room_id, principal)
        try:
            points = parse_gpx(payload.gpx, max_points=self._settings.gpx_max_points)
        except RouteParseError as exc:
            raise UnprocessableError(str(exc), code="invalid_gpx") from exc

        route = await self._routes.create(
            room_id=room_id,
            name=payload.name,
            wkt=to_linestring_wkt(points),
            point_count=len(points),
        )
        await self._session.commit()
        return RouteResponse.model_validate(route)

    async def list_routes(self, room_id: UUID, principal: Principal) -> list[RouteResponse]:
        """List the room's imported routes."""
        await get_accessible_room(self._session, room_id, principal)
        routes = await self._routes.list_for_room(room_id)
        return [RouteResponse.model_validate(route) for route in routes]

    async def progress(
        self,
        room_id: UUID,
        route_id: UUID,
        principal: Principal,
    ) -> list[MemberProgress]:
        """Fraction along the route for every member with a location."""
        await self._require_route(room_id, route_id, principal)
        rows = await self._routes.member_progress(route_id, room_id)
        return [MemberProgress(member_id=row.member_id, progress=row.progress) for row in rows]

    async def gaps(
        self,
        room_id: UUID,
        route_id: UUID,
        principal: Principal,
    ) -> list[RouteGap]:
        """Distance along the route between consecutive members."""
        await self._require_route(room_id, route_id, principal)
        rows = await self._routes.gaps(route_id, room_id)
        return [
            RouteGap(
                ahead_member_id=row.ahead_member_id,
                behind_member_id=row.behind_member_id,
                ahead_progress=row.ahead_progress,
                behind_progress=row.behind_progress,
                gap_meters=row.gap_meters,
            )
            for row in rows
        ]

    async def _require_route(
        self,
        room_id: UUID,
        route_id: UUID,
        principal: Principal,
    ) -> None:
        await get_accessible_room(self._session, room_id, principal)
        route = await self._routes.get_by_id(route_id)
        if route is None or route.room_id != room_id:
            raise NotFoundError("route not found", code="route_not_found")
