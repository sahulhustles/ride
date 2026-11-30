"""Leader/sweeper role assignment tests (Phase 4)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from httpx import AsyncClient

from tests.helpers import ORGANIZER_EMAIL, ORGANIZER_NAME, ORGANIZER_PASSWORD


async def test_organizer_assigns_leader_and_sweeper(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest: dict[str, Any],
) -> None:
    guest_id = guest["member"]["id"]

    leader = await client.patch(
        f"/api/v1/rooms/{room['id']}/members/{guest_id}/role",
        json={"role": "leader"},
        headers=auth_headers,
    )
    assert leader.status_code == 200, leader.text
    assert leader.json()["role"] == "leader"

    sweeper = await client.patch(
        f"/api/v1/rooms/{room['id']}/members/{guest_id}/role",
        json={"role": "sweeper"},
        headers=auth_headers,
    )
    assert sweeper.status_code == 200
    assert sweeper.json()["role"] == "sweeper"

    members = await client.get(f"/api/v1/rooms/{room['id']}/members", headers=auth_headers)
    updated = next(m for m in members.json() if m["id"] == guest_id)
    assert updated["role"] == "sweeper"


async def test_non_organizer_cannot_assign_roles(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
) -> None:
    other = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "roles-outsider@example.com",
            "password": "another-strong-passphrase",
            "display_name": "Outsider",
        },
    )
    assert other.status_code == 201
    outsider_headers = {"Authorization": f"Bearer {other.json()['access_token']}"}

    response = await client.patch(
        f"/api/v1/rooms/{room['id']}/members/{guest['member']['id']}/role",
        json={"role": "leader"},
        headers=outsider_headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "organizer_required"


async def test_guest_cannot_assign_roles(
    client: AsyncClient,
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
) -> None:
    response = await client.patch(
        f"/api/v1/rooms/{room['id']}/members/{guest['member']['id']}/role",
        json={"role": "leader"},
        headers=guest_headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "user_required"


async def test_organizer_role_is_not_assignable(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
) -> None:
    members = await client.get(f"/api/v1/rooms/{room['id']}/members", headers=auth_headers)
    organizer_member = next(m for m in members.json() if m["role"] == "organizer")

    response = await client.patch(
        f"/api/v1/rooms/{room['id']}/members/{organizer_member['id']}/role",
        json={"role": "organizer"},
        headers=auth_headers,
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "validation_error"


async def test_organizer_member_row_cannot_be_demoted(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
) -> None:
    members = await client.get(f"/api/v1/rooms/{room['id']}/members", headers=auth_headers)
    organizer_member = next(m for m in members.json() if m["role"] == "organizer")

    response = await client.patch(
        f"/api/v1/rooms/{room['id']}/members/{organizer_member['id']}/role",
        json={"role": "member"},
        headers=auth_headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "organizer_role_immutable"


async def test_unknown_member_returns_404(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
) -> None:
    response = await client.patch(
        f"/api/v1/rooms/{room['id']}/members/00000000-0000-0000-0000-000000000000/role",
        json={"role": "leader"},
        headers=auth_headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "member_not_found"


def _receive_until(ws: Any, expected_type: str, *, max_messages: int = 10) -> dict[str, Any]:
    for _ in range(max_messages):
        message = ws.receive_json()
        if message["type"] == "ping":
            ws.send_json({"type": "pong"})
            continue
        if message["type"] == expected_type:
            return message
    raise AssertionError(f"did not receive a {expected_type!r} frame")


def test_websocket_presence_includes_role(ws_client: Any) -> None:
    """A role assigned before connecting is visible in WS presence fan-out."""
    reg = ws_client.post(
        "/api/v1/auth/register",
        json={
            "email": ORGANIZER_EMAIL,
            "password": ORGANIZER_PASSWORD,
            "display_name": ORGANIZER_NAME,
        },
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    room = ws_client.post("/api/v1/rooms", json={"title": "Role Ride"}, headers=headers).json()
    room_id = UUID(room["id"])
    guest = ws_client.post(
        f"/api/v1/rooms/{room['code']}/join", json={"display_name": "Guest Rider"}
    ).json()
    guest_id = guest["member"]["id"]

    assigned = ws_client.patch(
        f"/api/v1/rooms/{room_id}/members/{guest_id}/role",
        json={"role": "sweeper"},
        headers=headers,
    )
    assert assigned.status_code == 200

    with (
        ws_client.websocket_connect(f"/api/v1/ws/rooms/{room_id}?token={token}") as organizer_ws,
        ws_client.websocket_connect(
            f"/api/v1/ws/rooms/{room_id}?token={guest['access_token']}"
        ) as _guest_ws,
    ):
        presence = _receive_until(organizer_ws, "presence")
        assert presence["payload"]["member_id"] == guest_id
        assert presence["payload"]["role"] == "sweeper"
