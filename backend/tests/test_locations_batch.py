"""Offline store-and-forward batch upload tests (Phase 4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.location_sample import LocationSample


def _item(index: int, *, recorded_at: datetime | None = None) -> dict[str, Any]:
    return {
        "latitude": 15.2993 + index * 0.00001,
        "longitude": 74.1240,
        "motion_state": "moving",
        "accuracy_m": 5.0,
        "heading": 90.0,
        "recorded_at": (recorded_at or datetime.now(UTC) - timedelta(minutes=index)).isoformat(),
    }


async def _count_for_member(session: AsyncSession, member_id: UUID) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(LocationSample)
            .where(LocationSample.member_id == member_id)
        )
        or 0
    )


async def test_batch_stores_fifty_locations(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    member_id = UUID(guest["member"]["id"])
    items = [_item(index) for index in range(50)]

    response = await client.post(
        f"/api/v1/rooms/{room['id']}/locations/batch",
        json=items,
        headers=guest_headers,
    )

    assert response.status_code == 201, response.text
    assert response.json()["accepted"] == 50

    assert await _count_for_member(db_session, member_id) == 50
    samples = (
        (
            await db_session.execute(
                select(LocationSample).where(LocationSample.member_id == member_id)
            )
        )
        .scalars()
        .all()
    )
    assert all(sample.received_at is not None for sample in samples)
    # received_at is the server receive time, not the client timestamp.
    assert all(sample.received_at >= sample.recorded_at for sample in samples)


async def test_batch_rejects_future_timestamp(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    future = datetime.now(UTC) + timedelta(hours=1)
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/locations/batch",
        json=[_item(0, recorded_at=future)],
        headers=guest_headers,
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "future_timestamp"


async def test_batch_rejects_invalid_motion_state(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    item = _item(0)
    item["motion_state"] = "flying"

    response = await client.post(
        f"/api/v1/rooms/{room['id']}/locations/batch",
        json=[item],
        headers=guest_headers,
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "validation_error"


async def test_batch_rejects_empty_payload(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/locations/batch",
        json=[],
        headers=guest_headers,
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "empty_batch"


async def test_batch_requires_authentication(
    client: AsyncClient,
    room: dict[str, Any],
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['id']}/locations/batch",
        json=[_item(0)],
    )

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "missing_token"


async def test_non_member_cannot_upload_batch(
    client: AsyncClient,
    room: dict[str, Any],
) -> None:
    other = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "batch-outsider@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Outsider",
        },
    )
    assert other.status_code == 201
    outsider_headers = {"Authorization": f"Bearer {other.json()['access_token']}"}

    response = await client.post(
        f"/api/v1/rooms/{room['id']}/locations/batch",
        json=[_item(0)],
        headers=outsider_headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "room_access_denied"
