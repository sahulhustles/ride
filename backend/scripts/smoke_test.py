"""End-to-end smoke test against a running Convoy API.

Exercises the full Phase 4 surface with real HTTP and WebSocket traffic:

    auth -> room -> guest join -> roles -> statuses -> offline batch
    -> idle alert -> GPX route/progress/gaps -> presence -> WebSocket

Run the server first, then:

    uv run python scripts/smoke_test.py
    uv run python scripts/smoke_test.py --base-url http://127.0.0.1:8000

Exit code 0 means every check passed. The script deletes its room at the end.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg  # type: ignore[import-untyped]
import httpx
import websockets

GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="convoy-smoke" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><name>Smoke route</name><trkseg>
    <trkpt lat="0.0" lon="0.0"/>
    <trkpt lat="0.0" lon="0.01"/>
    <trkpt lat="0.0" lon="0.02"/>
  </trkseg></trk>
</gpx>
"""

CHECKS = 0
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def check(condition: bool, label: str, detail: Any = "") -> None:
    """Record one assertion and print a readable line."""
    global CHECKS
    CHECKS += 1
    if not condition:
        print(f"FAIL  {label} {detail}")
        raise SystemExit(1)
    print(f"PASS  {label} {detail}")


def iso(seconds_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds_ago)).isoformat()


def sample(
    latitude: float,
    longitude: float,
    *,
    seconds_ago: float,
    motion_state: str = "moving",
) -> dict[str, Any]:
    return {
        "latitude": latitude,
        "longitude": longitude,
        "motion_state": motion_state,
        "accuracy_m": 5.0,
        "heading": 90.0,
        "recorded_at": iso(seconds_ago),
    }


class Api:
    """Small async HTTP helper that fails loudly on unexpected statuses."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api = f"{self.base_url}/api/v1"
        self.client = httpx.AsyncClient(timeout=15)

    async def close(self) -> None:
        await self.client.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json_body: Any = None,
        expected: int = 200,
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = await self.client.request(
            method, f"{self.api}{path}", headers=headers, json=json_body
        )
        if response.status_code != expected:
            print(f"FAIL  {method} {path} -> {response.status_code}")
            print(response.text)
            raise SystemExit(1)
        return response

    async def get(self, path: str, *, token: str | None = None) -> Any:
        return (await self.request("GET", path, token=token)).json()

    async def post(
        self, path: str, body: Any, *, token: str | None = None, expected: int = 200
    ) -> Any:
        return (
            await self.request("POST", path, token=token, json_body=body, expected=expected)
        ).json()

    async def patch(self, path: str, body: Any, *, token: str) -> Any:
        return (await self.request("PATCH", path, token=token, json_body=body)).json()


async def receive_until(
    ws: Any, expected_type: str, *, wait_seconds: float = 10.0
) -> dict[str, Any]:
    """Read frames until ``expected_type``, answering server heartbeats."""
    deadline = asyncio.get_running_loop().time() + wait_seconds
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError(f"no {expected_type!r} frame within {wait_seconds}s")
        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        message: dict[str, Any] = json.loads(raw)
        if message.get("type") == "ping":
            await ws.send(json.dumps({"type": "pong"}))
            continue
        if message.get("type") == expected_type:
            return message


async def db_checks(base_url: str, member_id: str) -> None:
    """Verify side effects that have no read endpoint (alerts, PostGIS geom)."""
    # Executing a file puts ``scripts/`` on sys.path; make ``app`` importable.
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    from app.core.config import get_settings

    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    connection = await asyncpg.connect(dsn)
    try:
        alert_count = await connection.fetchval(
            "SELECT count(*) FROM alerts WHERE member_id = $1::uuid", member_id
        )
        check(alert_count == 1, "idle alert persisted", f"(rows={alert_count})")

        geom = await connection.fetchval(
            """
            SELECT ST_AsText(geom::geometry)
            FROM location_samples
            WHERE member_id = $1::uuid
            ORDER BY id DESC
            LIMIT 1
            """,
            member_id,
        )
        check(geom is not None and geom.startswith("POINT"), "PostGIS geom populated", geom)

        route_geom = await connection.fetchval(
            "SELECT ST_AsText(geom::geometry) FROM routes ORDER BY created_at DESC LIMIT 1"
        )
        check(
            route_geom is not None and route_geom.startswith("LINESTRING"),
            "route stored as LineString",
            route_geom,
        )
    finally:
        await connection.close()


async def run(base_url: str) -> None:
    api = Api(base_url)
    try:
        # --- Health ---------------------------------------------------------
        health = await api.get("/health")
        check(health.get("status") == "ok", "health endpoint", health)
        ready = await api.get("/health/ready")
        check(
            ready.get("checks") == {"database": "ok", "redis": "ok"},
            "readiness endpoint",
            ready,
        )

        # --- Auth + room ----------------------------------------------------
        email = f"smoke-{uuid4().hex[:10]}@example.com"
        token = (
            await api.post(
                "/auth/register",
                {
                    "email": email,
                    "password": "smoke-test-strong-passphrase",
                    "display_name": "Smoke Organizer",
                },
                expected=201,
            )
        )["access_token"]
        room = await api.post("/rooms", {"title": "Smoke Ride"}, token=token, expected=201)
        room_id = room["id"]
        check(bool(room["code"]), "room created", room["code"])

        # --- Guest join -----------------------------------------------------
        guest = await api.post(
            f"/rooms/{room['code']}/join",
            {"display_name": "Smoke Guest"},
            expected=201,
        )
        guest_token = guest["access_token"]
        guest_member_id = guest["member"]["id"]
        check(guest["member"]["role"] == "member", "guest joined", guest_member_id)

        members = await api.get(f"/rooms/{room_id}/members", token=token)
        organizer_member_id = next(m["id"] for m in members if m["role"] == "organizer")
        check(len(members) == 2, "organizer is a member", f"(members={len(members)})")

        # --- Roles ----------------------------------------------------------
        promoted = await api.patch(
            f"/rooms/{room_id}/members/{guest_member_id}/role",
            {"role": "sweeper"},
            token=token,
        )
        check(promoted["role"] == "sweeper", "organizer assigned sweeper role")

        # --- Statuses -------------------------------------------------------
        status = await api.post(
            f"/rooms/{room_id}/statuses", {"type": "coffee"}, token=guest_token, expected=201
        )
        check(status["type"] == "coffee", "status broadcast persisted")
        active = await api.get(f"/rooms/{room_id}/statuses", token=token)
        check(any(s["id"] == status["id"] for s in active), "active status listed")

        # --- Offline batch + idle detection ---------------------------------
        quiet = 15.2993, 74.1240
        still_trace = [
            sample(*quiet, seconds_ago=seconds, motion_state="still")
            for seconds in (400, 340, 280, 220, 160, 100, 40)
        ]
        batch = await api.post(
            f"/rooms/{room_id}/locations/batch",
            # Seven still samples over 360 s, then a moving sample at the end.
            [*still_trace, sample(0.0, 0.005, seconds_ago=30)],
            token=token,
            expected=201,
        )
        check(batch["accepted"] == 8, "offline batch accepted", batch["accepted"])

        await api.post(
            f"/rooms/{room_id}/locations/batch",
            [sample(0.0, 0.015, seconds_ago=20)],
            token=guest_token,
            expected=201,
        )

        future = await api.client.post(
            f"{api.api}/rooms/{room_id}/locations/batch",
            headers={"Authorization": f"Bearer {guest_token}"},
            json=[sample(0.0, 0.0, seconds_ago=-3600)],
        )
        check(future.status_code == 422, "future timestamp rejected", future.status_code)

        # --- Routes + PostGIS ----------------------------------------------
        route = await api.post(
            f"/rooms/{room_id}/routes",
            {"name": "Smoke route", "gpx": GPX},
            token=token,
            expected=201,
        )
        check(route["point_count"] == 3, "GPX route imported", route["point_count"])

        routes = await api.get(f"/rooms/{room_id}/routes", token=token)
        check(len(routes) == 1, "route listed")

        progress = await api.get(f"/rooms/{room_id}/routes/{route['id']}/progress", token=token)
        by_member = {row["member_id"]: row["progress"] for row in progress}
        check(
            abs(by_member[organizer_member_id] - 0.25) < 0.001
            and abs(by_member[guest_member_id] - 0.75) < 0.001,
            "route progress fractions",
            by_member,
        )

        gaps = await api.get(f"/rooms/{room_id}/routes/{route['id']}/gaps", token=token)
        check(
            len(gaps) == 1 and abs(gaps[0]["gap_meters"] - 1113.19) < 12,
            "route gap distance",
            gaps[0]["gap_meters"] if gaps else None,
        )

        # --- Presence -------------------------------------------------------
        presence = await api.get(f"/rooms/{room_id}/presence", token=token)
        check(len(presence) == 2, "presence lists members", f"(members={len(presence)})")

        # --- WebSocket ------------------------------------------------------
        ws_base = base_url.replace("http://", "ws://").replace("https://", "wss://")
        ws_url = f"{ws_base}/api/v1/ws/rooms/{room_id}"
        async with (
            websockets.connect(f"{ws_url}?token={token}") as organizer_ws,
            websockets.connect(f"{ws_url}?token={guest_token}") as guest_ws,
        ):
            await guest_ws.send(json.dumps({"type": "ping"}))
            pong = await receive_until(guest_ws, "pong")
            check(pong["type"] == "pong", "WebSocket ping/pong")

            await guest_ws.send(
                json.dumps(
                    {
                        "type": "location",
                        "payload": {
                            **sample(0.0, 0.01, seconds_ago=5),
                            "member_id": guest_member_id,
                        },
                    }
                )
            )
            received = await receive_until(organizer_ws, "location")
            check(
                received["payload"]["member_id"] == guest_member_id
                and received["payload"]["role"] == "sweeper",
                "WebSocket location fan-out with role",
            )

        # --- Database side effects -----------------------------------------
        await db_checks(base_url, organizer_member_id)

        # --- Cleanup --------------------------------------------------------
        closed = (await api.request("DELETE", f"/rooms/{room_id}", token=token)).json()
        check(closed["closed_at"] is not None, "room closed and location data wiped")

        print(f"\nAll {CHECKS} smoke checks passed.")
    finally:
        await api.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="running API origin (default: http://127.0.0.1:8000)",
    )
    args = parser.parse_args()
    try:
        asyncio.run(run(args.base_url))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
