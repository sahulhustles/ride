"""Pure GPX parsing and WKT construction (Phase 4, AD-4).

Only the standard library is used, so the route domain has no third-party or
database dependencies. The service layer persists the resulting WKT through
geoalchemy2/PostGIS.
"""

from __future__ import annotations

from dataclasses import dataclass
from xml.etree import ElementTree

MAX_GPX_CHARS = 2_000_000


class RouteParseError(ValueError):
    """The uploaded document is not a usable GPX route."""


@dataclass(frozen=True, slots=True)
class GpxPoint:
    """A WGS84 point in GPX order (latitude, longitude)."""

    latitude: float
    longitude: float


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_gpx(document: str, *, max_points: int) -> list[GpxPoint]:
    """Extract ``trkpt``/``rtept`` points from a GPX document.

    Raises :class:`RouteParseError` for malformed XML, missing coordinates,
    too few points, or an oversized trace.
    """
    if len(document) > MAX_GPX_CHARS:
        raise RouteParseError("GPX document is too large")

    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as exc:
        raise RouteParseError("GPX document is not valid XML") from exc

    points: list[GpxPoint] = []
    for element in root.iter():
        if _local_name(element.tag) not in {"trkpt", "rtept"}:
            continue
        raw_lat = element.get("lat")
        raw_lon = element.get("lon")
        if raw_lat is None or raw_lon is None:
            raise RouteParseError("GPX point is missing lat/lon")
        try:
            latitude = float(raw_lat)
            longitude = float(raw_lon)
        except ValueError as exc:
            raise RouteParseError("GPX point has non-numeric lat/lon") from exc
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise RouteParseError("GPX point is outside valid WGS84 bounds")

        point = GpxPoint(latitude=latitude, longitude=longitude)
        if not points or points[-1] != point:
            points.append(point)
        if len(points) > max_points:
            raise RouteParseError(f"GPX route exceeds {max_points} points")

    if len(points) < 2:
        raise RouteParseError("GPX route needs at least two points")
    return points


def to_linestring_wkt(points: list[GpxPoint]) -> str:
    """Build an SRID-less WKT ``LINESTRING`` in longitude/latitude order."""
    coordinates = ", ".join(f"{point.longitude} {point.latitude}" for point in points)
    return f"LINESTRING({coordinates})"
