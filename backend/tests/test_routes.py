"""GPX import and PostGIS route progress/gap tests (Phase 4, AD-4)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.repositories.location_sample import LocationSampleRepository

GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="convoy-test" xmlns="http://www.topografix.com/GPX/1/1">
  <trk>
    <name>Equator test route</name>
    <trkseg>
      <trkpt lat="0.0" lon="0.0"/>
      <trkpt lat="0.0" lon="0.01"/>
      <trkpt lat="0.0" lon="0.02"/>
    </trkseg>
  </trk>
</gpx>
"""


async def _organizer_member_id(client: AsyncClient, room_id: UUID, headers: dict[str, str]) -> UUID:
    response = await client.get(f"/api/v1/rooms/{room_id}/members", headers=headers)
    organizer = next(m for m in response.json() if m["role"] == "organizer")
    return UUID(organizer["id"])


async def _import_route(
    client: AsyncClient,
    room_id: UUID,
    headers: dict[str, str],
    *,
    gpx: str = GPX,
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/rooms/{room_id}/routes",
        json={"name": "Equator test route", "gpx": gpx},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_import_gpx_route(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
) -> None:
    body = await _import_route(client, UUID(room["id"]), auth_headers)

    assert body["name"] == "Equator test route"
    assert body["point_count"] == 3

    listed = await client.get(f"/api/v1/rooms/{room['id']}/routes", headers=auth_headers)
    assert listed.status_code == 200
    assert [route["id"] for route in listed.json()] == [body["id"]]


async def test_route_progress_and_gaps(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    room_id = UUID(room["id"])
    organizer_id = await _organizer_member_id(client, room_id, auth_headers)
    guest_id = UUID(guest["member"]["id"])
    route = await _import_route(client, room_id, auth_headers)

    repository = LocationSampleRepository(db_session)
    await repository.create(
        member_id=organizer_id,
        latitude=0.0,
        longitude=0.005,
        motion_state="moving",
        recorded_at=utcnow(),
    )
    await repository.create(
        member_id=guest_id,
        latitude=0.0,
        longitude=0.015,
        motion_state="moving",
        recorded_at=utcnow(),
    )
    await db_session.commit()

    progress = await client.get(
        f"/api/v1/rooms/{room_id}/routes/{route['id']}/progress",
        headers=auth_headers,
    )
    assert progress.status_code == 200, progress.text
    by_member = {UUID(row["member_id"]): row["progress"] for row in progress.json()}
    assert by_member[organizer_id] == pytest.approx(0.25, abs=0.001)
    assert by_member[guest_id] == pytest.approx(0.75, abs=0.001)

    gaps = await client.get(
        f"/api/v1/rooms/{room_id}/routes/{route['id']}/gaps",
        headers=auth_headers,
    )
    assert gaps.status_code == 200, gaps.text
    rows = gaps.json()
    assert len(rows) == 1
    assert rows[0]["ahead_member_id"] == str(guest_id)
    assert rows[0]["behind_member_id"] == str(organizer_id)
    # 0.01 degrees of longitude at the equator is ~1113 m.
    assert rows[0]["gap_meters"] == pytest.approx(1113.19, rel=0.01)


async def test_invalid_gpx_is_rejected(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/routes",
        json={
            "name": "Broken",
            "gpx": '<gpx><trk><trkseg><trkpt lat="1" lon="2"/></trkseg></trk></gpx>',
        },
        headers=auth_headers,
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_gpx"


async def test_non_member_cannot_import_route(
    client: AsyncClient,
    room: dict[str, Any],
) -> None:
    other = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "routes-outsider@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Outsider",
        },
    )
    assert other.status_code == 201
    outsider_headers = {"Authorization": f"Bearer {other.json()['access_token']}"}

    response = await client.post(
        f"/api/v1/rooms/{room['id']}/routes",
        json={"name": "Nope", "gpx": GPX},
        headers=outsider_headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "room_access_denied"
