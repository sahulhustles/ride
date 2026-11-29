"""Room lifecycle tests: create, join, members, close (AD-3)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.models.location_sample import LocationSample
from app.models.member import Member
from tests.helpers import ORGANIZER_NAME, parse_dt


async def test_create_room_returns_invite_code_and_ttl(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    response = await client.post(
        "/api/v1/rooms",
        json={"title": "Coast Run", "default_ttl_hours": 8},
        headers=auth_headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "Coast Run"
    assert len(body["code"]) == 8
    assert body["default_ttl_hours"] == 8
    assert body["closed_at"] is None
    lifetime = parse_dt(body["expires_at"]) - parse_dt(body["created_at"])
    assert abs(lifetime - timedelta(hours=8)) < timedelta(seconds=60)


async def test_create_room_uses_default_ttl(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    response = await client.post(
        "/api/v1/rooms", json={"title": "Default TTL"}, headers=auth_headers
    )

    assert response.status_code == 201
    body = response.json()
    assert body["default_ttl_hours"] == 24
    lifetime = parse_dt(body["expires_at"]) - parse_dt(body["created_at"])
    assert abs(lifetime - timedelta(hours=24)) < timedelta(seconds=60)


async def test_create_room_requires_authentication(client: AsyncClient) -> None:
    response = await client.post("/api/v1/rooms", json={"title": "Anonymous"})

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "missing_token"


async def test_join_room_as_guest(client: AsyncClient, room: dict[str, Any]) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room['code']}/join",
        json={"display_name": "Guest Rider"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["principal"]["type"] == "guest"
    assert body["principal"]["room_id"] == room["id"]
    assert body["principal"]["role"] == "member"
    assert body["member"]["user_id"] is None
    assert body["member"]["guest_id"] == body["principal"]["id"]
    assert body["member"]["room_id"] == room["id"]
    assert body["room"]["id"] == room["id"]

    headers = {"Authorization": f"Bearer {body['access_token']}"}
    fetch = await client.get(f"/api/v1/rooms/{room['id']}", headers=headers)
    assert fetch.status_code == 200


async def test_join_returns_guest_token_in_the_response_body(
    client: AsyncClient, room: dict[str, Any]
) -> None:
    """The mobile contract: the JWT travels in the JSON body, nothing else."""
    response = await client.post(
        f"/api/v1/rooms/{room['code']}/join",
        json={"display_name": "Mobile Rider"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0

    token = body["access_token"]
    assert isinstance(token, str)
    assert token.count(".") == 2  # a real JWS, not a placeholder
    assert body["principal"]["type"] == "guest"

    # No side channel: the token is only in the body.
    assert "set-cookie" not in response.headers
    assert "access_token" not in response.headers

    # The returned string is directly usable as a bearer token.
    authorized = await client.get(
        f"/api/v1/rooms/{room['id']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert authorized.status_code == 200
    assert authorized.json()["id"] == room["id"]


async def test_create_room_inserts_organizer_member(
    client: AsyncClient,
    room: dict[str, Any],
    organizer: dict[str, Any],
    auth_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    """The organizer is a real member: user_id set, role organizer, no guest_id."""
    response = await client.get(f"/api/v1/rooms/{room['id']}/members", headers=auth_headers)

    assert response.status_code == 200
    members = response.json()
    organizer_members = [
        member for member in members if member["user_id"] == organizer["principal"]["id"]
    ]
    assert len(organizer_members) == 1

    row = organizer_members[0]
    assert row["room_id"] == room["id"]
    assert row["guest_id"] is None
    assert row["role"] == "organizer"
    assert row["display_name"] == ORGANIZER_NAME

    # And it is a persisted row, not something the endpoint synthesizes.
    persisted = await db_session.scalar(
        select(Member).where(
            Member.room_id == UUID(room["id"]),
            Member.user_id == UUID(organizer["principal"]["id"]),
        )
    )
    assert persisted is not None
    assert persisted.role == "organizer"


async def test_join_unknown_room_returns_404(client: AsyncClient) -> None:
    response = await client.post("/api/v1/rooms/zzzzzzzz/join", json={"display_name": "Lost Rider"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "room_not_found", "message": "room not found"}}


async def test_join_closed_room_returns_409(
    client: AsyncClient, room: dict[str, Any], auth_headers: dict[str, str]
) -> None:
    await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)

    response = await client.post(
        f"/api/v1/rooms/{room['code']}/join",
        json={"display_name": "Late Rider"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "room_closed"


async def test_list_members_includes_organizer_and_guest(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    response = await client.get(f"/api/v1/rooms/{room['id']}/members", headers=guest_headers)

    assert response.status_code == 200
    members = response.json()
    assert len(members) == 2
    assert {member["display_name"] for member in members} == {
        ORGANIZER_NAME,
        "Guest Rider",
    }
    user_members = [member for member in members if member["user_id"] is not None]
    assert len(user_members) == 1
    assert user_members[0]["guest_id"] is None


async def test_outsider_cannot_read_room(client: AsyncClient, room: dict[str, Any]) -> None:
    other = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "other@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Other Organizer",
        },
    )
    headers = {"Authorization": f"Bearer {other.json()['access_token']}"}

    response = await client.get(f"/api/v1/rooms/{room['id']}/members", headers=headers)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "room_access_denied"


async def test_get_unknown_room_returns_404(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    response = await client.get(f"/api/v1/rooms/{uuid4()}", headers=auth_headers)

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "room_not_found"


async def test_close_room_wipes_location_data(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    auth_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    db_session.add(
        LocationSample(
            member_id=UUID(guest["member"]["id"]),
            latitude=15.2993,
            longitude=74.1240,
            recorded_at=utcnow(),
        )
    )
    await db_session.commit()

    response = await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["closed_at"] is not None
    remaining = await db_session.scalar(select(func.count()).select_from(LocationSample))
    assert remaining == 0


async def test_closed_room_blocks_guest_and_statuses(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
    auth_headers: dict[str, str],
) -> None:
    await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)

    guest_read = await client.get(f"/api/v1/rooms/{room['id']}", headers=guest_headers)
    assert guest_read.status_code == 403
    assert guest_read.json()["detail"]["code"] == "room_closed"

    organizer_status = await client.post(
        f"/api/v1/rooms/{room['id']}/statuses",
        json={"type": "wait"},
        headers=auth_headers,
    )
    assert organizer_status.status_code == 409
    assert organizer_status.json()["detail"]["code"] == "room_closed"


async def test_close_room_twice_returns_409(
    client: AsyncClient, room: dict[str, Any], auth_headers: dict[str, str]
) -> None:
    first = await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)
    assert first.status_code == 200

    second = await client.delete(f"/api/v1/rooms/{room['id']}", headers=auth_headers)
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "room_already_closed"


async def test_close_room_requires_the_organizer(client: AsyncClient, room: dict[str, Any]) -> None:
    other = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "not-the-organizer@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Not The Organizer",
        },
    )
    headers = {"Authorization": f"Bearer {other.json()['access_token']}"}

    response = await client.delete(f"/api/v1/rooms/{room['id']}", headers=headers)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "organizer_required"
