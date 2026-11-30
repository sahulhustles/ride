"""Pure idle-detection engine (Phase 4).

No FastAPI, database, or Redis imports: the engine consumes anything that looks
like a :class:`LocationSample` (the ORM model satisfies the protocol) and returns
a plain :class:`IdleAlert`. This keeps the hysteresis rules deterministic and
unit-testable with synthetic GPS traces.

Algorithm
---------
Walk samples in ``recorded_at`` order and maintain a *still cluster*:

* a sample whose ``motion_state`` is not ``still`` breaks the cluster;
* a ``still`` sample farther than ``DWELL_RADIUS_METERS`` from the cluster
  anchor starts a new cluster;
* a ``still`` sample inside the radius extends the cluster, and once the cluster
  has lasted ``IDLE_THRESHOLD_SECONDS`` an :class:`IdleAlert` is emitted.

The "anchor" rule is the hysteresis: a rider must remain inside one small
circle for the whole threshold, so passing through a junction or a short red
light never produces an alert.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

EARTH_RADIUS_METERS = 6_371_000.0


class LocationSampleLike(Protocol):
    """Structural type accepted by :func:`detect_idle`.

    ``app.models.location_sample.LocationSample`` satisfies it without the domain
    layer importing the ORM.
    """

    member_id: UUID
    latitude: float
    longitude: float
    motion_state: str
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class IdleAlert:
    """A member has been still inside one small radius for long enough."""

    member_id: UUID
    latitude: float
    longitude: float
    since: datetime
    detected_at: datetime
    sample_count: int


@dataclass(slots=True)
class _Cluster:
    anchor_latitude: float
    anchor_longitude: float
    started_at: datetime
    sample_count: int


def haversine_meters(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float,
) -> float:
    """Great-circle distance between two WGS84 points, in metres."""
    lat_a = math.radians(latitude_a)
    lat_b = math.radians(latitude_b)
    delta_lat = lat_b - lat_a
    delta_lon = math.radians(longitude_b - longitude_a)

    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat_a) * math.cos(lat_b) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_METERS * math.asin(math.sqrt(a))


def detect_idle(
    samples: Sequence[LocationSampleLike],
    *,
    threshold_seconds: float,
    radius_meters: float,
) -> IdleAlert | None:
    """Return the first idle alert in ``samples``, or ``None``.

    ``samples`` may be in any order; they are sorted by ``recorded_at`` first.
    The engine is stateless, so callers pass the member's recent history.
    """
    if not samples:
        return None

    ordered = sorted(samples, key=lambda sample: sample.recorded_at)
    cluster: _Cluster | None = None

    for sample in ordered:
        if sample.motion_state != "still":
            cluster = None
            continue

        if cluster is None:
            cluster = _Cluster(
                anchor_latitude=sample.latitude,
                anchor_longitude=sample.longitude,
                started_at=sample.recorded_at,
                sample_count=1,
            )
            continue

        distance = haversine_meters(
            cluster.anchor_latitude,
            cluster.anchor_longitude,
            sample.latitude,
            sample.longitude,
        )
        if distance > radius_meters:
            cluster = _Cluster(
                anchor_latitude=sample.latitude,
                anchor_longitude=sample.longitude,
                started_at=sample.recorded_at,
                sample_count=1,
            )
            continue

        cluster.sample_count += 1
        dwell_seconds = (sample.recorded_at - cluster.started_at).total_seconds()
        if dwell_seconds >= threshold_seconds:
            return IdleAlert(
                member_id=sample.member_id,
                latitude=sample.latitude,
                longitude=sample.longitude,
                since=cluster.started_at,
                detected_at=sample.recorded_at,
                sample_count=cluster.sample_count,
            )

    return None
