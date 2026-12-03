"""Last-known-position endpoint tests (Phase 5, AD-8)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.location_sample import LocationSampleRepository


async def _member_id(
    client: AsyncClient, room_id: UUID, headers: dict[str, str], *, role: str = "organizer"
) -> UUID:
    response = await client.get(f"/api/v1/rooms/{room_id}/members", headers=headers)
    member = next(m for m in response.json() if m["role"] == role)
    return UUID(member["id"])


async def _add_sample(
    session: AsyncSession,
    member_id: UUID,
    *,
    latitude: float,
    longitude: float,
    recorded_at: datetime,
    motion_state: str = "moving",
) -> None:
    await LocationSampleRepository(session).create(
        member_id=member_id,
        latitude=latitude,
        longitude=longitude,
        motion_state=motion_state,
        recorded_at=recorded_at,
        accuracy_m=4.5,
        heading=180.0,
    )


async def test_latest_returns_one_newest_sample_per_member(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    room_id = UUID(room["id"])
    organizer_id = await _member_id(client, room_id, auth_headers)
    guest_id = UUID(guest["member"]["id"])
    base = datetime.now(UTC) - timedelta(minutes=10)

    await _add_sample(db_session, organizer_id, latitude=15.1, longitude=74.1, recorded_at=base)
    await _add_sample(
        db_session,
        organizer_id,
        latitude=15.2,
        longitude=74.2,
        recorded_at=base + timedelta(minutes=5),
        motion_state="still",
    )
    await _add_sample(db_session, guest_id, latitude=15.3, longitude=74.3, recorded_at=base)
    await db_session.commit()

    response = await client.get(f"/api/v1/rooms/{room_id}/locations/latest", headers=auth_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body) == 2

    by_member = {UUID(entry["member_id"]): entry for entry in body}
    assert set(by_member) == {organizer_id, guest_id}
    organizer = by_member[organizer_id]
    assert organizer["latitude"] == 15.2
    assert organizer["longitude"] == 74.2
    assert organizer["motion_state"] == "still"
    assert organizer["display_name"]
    assert organizer["role"] == "organizer"
    assert set(organizer) == {
        "member_id",
        "display_name",
        "role",
        "latitude",
        "longitude",
        "motion_state",
        "accuracy_m",
        "heading",
        "recorded_at",
        "received_at",
    }


async def test_latest_omits_members_without_samples(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    room_id = UUID(room["id"])
    organizer_id = await _member_id(client, room_id, auth_headers)

    # The guest joined but never uploaded a sample.
    await _add_sample(
        db_session,
        organizer_id,
        latitude=15.1,
        longitude=74.1,
        recorded_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    await db_session.commit()

    response = await client.get(f"/api/v1/rooms/{room_id}/locations/latest", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert [entry["member_id"] for entry in response.json()] == [str(organizer_id)]


async def test_latest_uses_recorded_at_not_insert_order(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """A late-arriving older fix must not replace the real newest position."""
    room_id = UUID(room["id"])
    organizer_id = await _member_id(client, room_id, auth_headers)
    base = datetime.now(UTC) - timedelta(minutes=10)

    # Newer fix arrives first, then the offline queue flushes an older fix.
    await _add_sample(
        db_session,
        organizer_id,
        latitude=15.9,
        longitude=74.9,
        recorded_at=base + timedelta(minutes=5),
    )
    await _add_sample(
        db_session,
        organizer_id,
        latitude=15.0,
        longitude=74.0,
        recorded_at=base,
    )
    await db_session.commit()

    response = await client.get(f"/api/v1/rooms/{room_id}/locations/latest", headers=auth_headers)

    assert response.status_code == 200, response.text
    entries = response.json()
    assert len(entries) == 1
    assert entries[0]["latitude"] == 15.9
    assert entries[0]["longitude"] == 74.9


async def test_latest_is_available_to_guests(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    room_id = UUID(room["id"])
    guest_id = UUID(guest["member"]["id"])
    await _add_sample(
        db_session,
        guest_id,
        latitude=15.3,
        longitude=74.3,
        recorded_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    await db_session.commit()

    response = await client.get(f"/api/v1/rooms/{room_id}/locations/latest", headers=guest_headers)

    assert response.status_code == 200, response.text
    assert response.json()[0]["member_id"] == str(guest_id)


async def test_non_member_cannot_read_latest(
    client: AsyncClient,
    room: dict[str, Any],
    auth_headers: dict[str, str],
) -> None:
    outsider = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "latest-outsider@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Outsider",
        },
    )
    assert outsider.status_code == 201
    outsider_headers = {"Authorization": f"Bearer {outsider.json()['access_token']}"}

    response = await client.get(
        f"/api/v1/rooms/{room['id']}/locations/latest", headers=outsider_headers
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "room_access_denied"


async def test_latest_rejects_closed_rooms(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
) -> None:
    close = await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)
    assert close.status_code == 200

    response = await client.get(
        f"/api/v1/rooms/{room['id']}/locations/latest", headers=auth_headers
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "room_closed"


async def test_latest_requires_authentication(
    client: AsyncClient,
    room: dict[str, Any],
) -> None:
    response = await client.get(f"/api/v1/rooms/{room['id']}/locations/latest")

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "missing_token"
