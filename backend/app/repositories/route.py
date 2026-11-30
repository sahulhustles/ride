"""Route persistence and PostGIS linear-referencing queries (Phase 4, AD-4)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from geoalchemy2.elements import WKTElement
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.models.route import Route


@dataclass(frozen=True, slots=True)
class MemberProgressRow:
    """One member's fraction along a route (0.0 at start, 1.0 at end)."""

    member_id: UUID
    progress: float


@dataclass(frozen=True, slots=True)
class RouteGapRow:
    """Distance along the route between two consecutive members."""

    ahead_member_id: UUID
    behind_member_id: UUID
    ahead_progress: float
    behind_progress: float
    gap_meters: float


class RouteRepository:
    """All queries touching ``routes`` and route-relative location math."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, *, room_id: UUID, name: str, wkt: str, point_count: int) -> Route:
        """Insert a route from a WKT ``LINESTRING`` (longitude latitude order)."""
        route = Route(
            room_id=room_id,
            name=name,
            point_count=point_count,
            geom=WKTElement(wkt, srid=4326),
            created_at=utcnow(),
        )
        self._session.add(route)
        await self._session.flush()
        return route

    async def get_by_id(self, route_id: UUID) -> Route | None:
        return await self._session.get(Route, route_id)

    async def list_for_room(self, room_id: UUID) -> Sequence[Route]:
        result = await self._session.execute(
            select(Route).where(Route.room_id == room_id).order_by(Route.created_at, Route.id)
        )
        return result.scalars().all()

    async def progress_for_member(self, route_id: UUID, member_id: UUID) -> float | None:
        """``ST_LineLocatePoint`` for a member's newest sample, or ``None``."""
        result = await self._session.execute(
            text(
                """
                SELECT ST_LineLocatePoint(
                    r.geom::geometry,
                    latest.geom::geometry
                ) AS progress
                FROM routes r
                JOIN LATERAL (
                    SELECT geom
                    FROM location_samples
                    WHERE member_id = :member_id
                      AND geom IS NOT NULL
                    ORDER BY recorded_at DESC, id DESC
                    LIMIT 1
                ) AS latest ON true
                WHERE r.id = :route_id
                """
            ),
            {"route_id": route_id, "member_id": member_id},
        )
        value = result.scalar_one_or_none()
        return float(value) if value is not None else None

    async def member_progress(self, route_id: UUID, room_id: UUID) -> list[MemberProgressRow]:
        """Progress of every room member whose newest sample has a geometry."""
        result = await self._session.execute(
            text(
                """
                WITH latest AS (
                    SELECT DISTINCT ON (ls.member_id)
                           ls.member_id, ls.geom
                    FROM location_samples ls
                    JOIN members m ON m.id = ls.member_id
                    WHERE m.room_id = :room_id
                      AND ls.geom IS NOT NULL
                    ORDER BY ls.member_id, ls.recorded_at DESC, ls.id DESC
                )
                SELECT latest.member_id,
                       ST_LineLocatePoint(r.geom::geometry, latest.geom::geometry) AS progress
                FROM latest
                CROSS JOIN routes r
                WHERE r.id = :route_id
                ORDER BY progress
                """
            ),
            {"route_id": route_id, "room_id": room_id},
        )
        return [
            MemberProgressRow(member_id=row.member_id, progress=float(row.progress))
            for row in result
        ]

    async def gaps(self, route_id: UUID, room_id: UUID) -> list[RouteGapRow]:
        """Distance along the route between consecutive members, ordered by progress."""
        result = await self._session.execute(
            text(
                """
                WITH latest AS (
                    SELECT DISTINCT ON (ls.member_id)
                           ls.member_id, ls.geom
                    FROM location_samples ls
                    JOIN members m ON m.id = ls.member_id
                    WHERE m.room_id = :room_id
                      AND ls.geom IS NOT NULL
                    ORDER BY ls.member_id, ls.recorded_at DESC, ls.id DESC
                ),
                ranked AS (
                    SELECT latest.member_id,
                           ST_LineLocatePoint(r.geom::geometry, latest.geom::geometry) AS progress,
                           row_number() OVER (
                               ORDER BY ST_LineLocatePoint(
                                   r.geom::geometry, latest.geom::geometry
                               )
                           ) AS position
                    FROM latest
                    CROSS JOIN routes r
                    WHERE r.id = :route_id
                )
                SELECT ahead.member_id AS ahead_member_id,
                       behind.member_id AS behind_member_id,
                       ahead.progress AS ahead_progress,
                       behind.progress AS behind_progress,
                       ST_Length(
                           ST_LineSubstring(
                               r.geom::geometry, behind.progress, ahead.progress
                           )::geography
                       ) AS gap_meters
                FROM ranked ahead
                JOIN ranked behind ON behind.position = ahead.position - 1
                CROSS JOIN routes r
                WHERE r.id = :route_id
                ORDER BY ahead.progress
                """
            ),
            {"route_id": route_id, "room_id": room_id},
        )
        return [
            RouteGapRow(
                ahead_member_id=row.ahead_member_id,
                behind_member_id=row.behind_member_id,
                ahead_progress=float(row.ahead_progress),
                behind_progress=float(row.behind_progress),
                gap_meters=float(row.gap_meters),
            )
            for row in result
        ]
