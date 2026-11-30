"""Pure idle-detection unit tests with synthetic GPS traces (Phase 4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.domain.idle_detection import detect_idle, haversine_meters

BASE = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
MEMBER_ID = UUID("22222222-2222-2222-2222-222222222222")


@dataclass(frozen=True)
class Sample:
    member_id: UUID
    latitude: float
    longitude: float
    motion_state: str
    recorded_at: datetime


def _sample(
    seconds: int,
    *,
    latitude: float = 15.2993,
    longitude: float = 74.1240,
    motion_state: str = "still",
) -> Sample:
    return Sample(
        member_id=MEMBER_ID,
        latitude=latitude,
        longitude=longitude,
        motion_state=motion_state,
        recorded_at=BASE + timedelta(seconds=seconds),
    )


def test_stationary_still_trace_emits_idle_alert() -> None:
    samples = [_sample(60 * index) for index in range(7)]  # 0s .. 360s

    alert = detect_idle(samples, threshold_seconds=300, radius_meters=50)

    assert alert is not None
    assert alert.member_id == MEMBER_ID
    assert alert.since == BASE
    assert alert.detected_at == BASE + timedelta(seconds=300)
    assert alert.sample_count == 6


def test_red_light_below_threshold_does_not_alert() -> None:
    samples = [_sample(0), _sample(60)]

    assert detect_idle(samples, threshold_seconds=300, radius_meters=50) is None


def test_moving_trace_does_not_alert() -> None:
    samples = [
        _sample(index * 60, longitude=74.1240 + index * 0.001, motion_state="moving")
        for index in range(10)
    ]

    assert detect_idle(samples, threshold_seconds=300, radius_meters=50) is None


def test_motion_state_breaks_the_still_cluster() -> None:
    """Two short still stops separated by movement are not one long stop."""
    samples = [
        _sample(0),
        _sample(60),
        _sample(120),
        _sample(180),
        _sample(240),
        _sample(250, motion_state="moving"),
        _sample(260),
        _sample(320),
        _sample(380),
        _sample(440),
        _sample(500),
    ]

    assert detect_idle(samples, threshold_seconds=300, radius_meters=50) is None


def test_leaving_the_radius_resets_hysteresis() -> None:
    """A rider who moves > radius must restart the dwell clock."""
    samples = [
        _sample(0),
        _sample(60),
        _sample(120),
        _sample(180),
        _sample(240),
        # ~111 m east of the anchor: outside the 50 m radius.
        _sample(300, longitude=74.1250),
        _sample(360, longitude=74.1250),
        _sample(420, longitude=74.1250),
        _sample(480, longitude=74.1250),
        _sample(540, longitude=74.1250),
    ]

    assert detect_idle(samples, threshold_seconds=300, radius_meters=50) is None


def test_out_of_order_samples_are_sorted() -> None:
    samples = [_sample(60 * index) for index in (3, 0, 6, 1, 5, 2, 4)]

    alert = detect_idle(samples, threshold_seconds=300, radius_meters=50)

    assert alert is not None
    assert alert.detected_at == BASE + timedelta(seconds=300)


def test_haversine_distance_is_sane() -> None:
    # One degree of longitude at the equator is ~111.3 km.
    distance = haversine_meters(0.0, 0.0, 0.0, 1.0)

    assert 111_000 < distance < 111_500


def test_no_samples_returns_none() -> None:
    assert detect_idle([], threshold_seconds=300, radius_meters=50) is None
