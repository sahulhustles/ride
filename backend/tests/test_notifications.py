"""FCM dispatcher tests using a stubbed transport (Phase 5, AD-6/AD-7).

No Firebase credentials and no network are used: the dispatcher is injected with a
synchronous transport stub, exactly like the real one is offloaded with
``asyncio.to_thread``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.domain.alerts import AlertNotification, LoggingNotificationDispatcher
from app.models.device_token import DeviceToken
from app.realtime.connection_manager import ConnectionManager
from app.services.notifications import (
    CompositeNotificationDispatcher,
    FcmNotificationDispatcher,
    FcmSendResult,
    build_dispatcher,
)


@dataclass
class StubTransport:
    """Records multicast calls and returns scripted per-token results."""

    fail_codes: dict[str, str] = field(default_factory=dict)
    error: Exception | None = None
    calls: list[tuple[list[str], dict[str, str]]] = field(default_factory=list)

    def send_multicast(self, tokens: Sequence[str], data: dict[str, str]) -> list[FcmSendResult]:
        self.calls.append((list(tokens), dict(data)))
        if self.error is not None:
            raise self.error
        return [
            FcmSendResult(
                token=token,
                success=token not in self.fail_codes,
                error_code=self.fail_codes.get(token),
            )
            for token in tokens
        ]


class FakeConnections:
    """Minimal ``ConnectionManager`` stand-in for connected-member exclusion."""

    def __init__(self, member_ids: Sequence[UUID] = ()) -> None:
        self._member_ids = list(member_ids)

    def get_room_member_ids(self, room_id: UUID) -> list[UUID]:
        return list(self._member_ids)


async def _organizer_member_id(client: AsyncClient, room_id: UUID, headers: dict[str, str]) -> UUID:
    response = await client.get(f"/api/v1/rooms/{room_id}/members", headers=headers)
    organizer = next(m for m in response.json() if m["role"] == "organizer")
    return UUID(organizer["id"])


async def _register(
    client: AsyncClient, room_id: UUID, headers: dict[str, str], token: str
) -> None:
    response = await client.post(
        f"/api/v1/rooms/{room_id}/devices",
        json={"token": token, "platform": "android"},
        headers=headers,
    )
    assert response.status_code == 201, response.text


def _notification(room_id: UUID, trigger: UUID) -> AlertNotification:
    return AlertNotification(
        alert_id=uuid4(),
        room_id=room_id,
        type="idle",
        member_ids=(trigger,),
        triggering_member_id=trigger,
        latitude=15.2993,
        longitude=74.1240,
        created_at=datetime.now(UTC),
        aggregated=False,
    )


def _dispatcher(
    app: Any,
    settings: Settings,
    transport: StubTransport,
    connected: Sequence[UUID] = (),
) -> FcmNotificationDispatcher:
    return FcmNotificationDispatcher(
        app.state.session_factory,
        settings,
        transport=transport,
        connection_manager=cast(ConnectionManager, FakeConnections(connected)),
    )


async def test_only_offline_members_other_than_the_trigger_receive_a_push(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
    app: Any,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    organizer_id = await _organizer_member_id(client, room_id, auth_headers)
    guest_id = UUID(guest["member"]["id"])
    await _register(client, room_id, auth_headers, "organizer-token")
    await _register(client, room_id, guest_headers, "guest-token")

    transport = StubTransport()
    notification = _notification(room_id, guest_id)
    await _dispatcher(app, settings, transport).dispatch(notification)

    assert len(transport.calls) == 1
    tokens, data = transport.calls[0]
    assert tokens == ["organizer-token"]
    assert organizer_id != guest_id
    assert data == {
        "room_id": str(room_id),
        "alert_id": str(notification.alert_id),
        "alert_type": "idle",
        "member_ids": json.dumps([str(guest_id)]),
    }
    # Data-only payloads never carry raw coordinates (AD-6).
    assert "latitude" not in data
    assert "longitude" not in data


async def test_members_connected_over_websocket_are_skipped(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest: dict[str, Any],
    guest_headers: dict[str, str],
    app: Any,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    organizer_id = await _organizer_member_id(client, room_id, auth_headers)
    guest_id = UUID(guest["member"]["id"])
    await _register(client, room_id, auth_headers, "organizer-token")
    await _register(client, room_id, guest_headers, "guest-token")

    transport = StubTransport()
    await _dispatcher(app, settings, transport, connected=[organizer_id, guest_id]).dispatch(
        _notification(room_id, guest_id)
    )

    assert transport.calls == []


async def test_unregistered_tokens_are_deleted(
    client: AsyncClient,
    auth_headers: dict[str, str],
    room: dict[str, Any],
    guest_headers: dict[str, str],
    app: Any,
    settings: Settings,
    db_session: AsyncSession,
) -> None:
    room_id = UUID(room["id"])
    await _register(client, room_id, auth_headers, "stale-token")
    await _register(client, room_id, guest_headers, "live-token")

    transport = StubTransport(fail_codes={"stale-token": "UNREGISTERED"})
    await _dispatcher(app, settings, transport).dispatch(_notification(room_id, uuid4()))

    assert len(transport.calls) == 1
    remaining = (await db_session.execute(select(DeviceToken.token))).scalars().all()
    assert remaining == ["live-token"]


async def test_transient_failures_keep_the_token(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
    app: Any,
    settings: Settings,
    db_session: AsyncSession,
) -> None:
    room_id = UUID(room["id"])
    await _register(client, room_id, guest_headers, "flaky-token")

    transport = StubTransport(fail_codes={"flaky-token": "UNAVAILABLE"})
    await _dispatcher(app, settings, transport).dispatch(_notification(room_id, uuid4()))

    count = await db_session.scalar(select(DeviceToken.token))
    assert count == "flaky-token"


async def test_provider_errors_are_swallowed(
    client: AsyncClient,
    room: dict[str, Any],
    guest_headers: dict[str, str],
    app: Any,
    settings: Settings,
) -> None:
    room_id = UUID(room["id"])
    await _register(client, room_id, guest_headers, "token")

    transport = StubTransport(error=RuntimeError("firebase exploded"))
    # Must not raise: the alert is already committed.
    await _dispatcher(app, settings, transport).dispatch(_notification(room_id, uuid4()))


def test_dispatcher_falls_back_to_logging_without_fcm(app: Any) -> None:
    disabled = Settings(_env_file=None, fcm_enabled=False)
    assert isinstance(
        build_dispatcher(disabled, app.state.session_factory),
        LoggingNotificationDispatcher,
    )

    no_credentials = Settings(_env_file=None, fcm_enabled=True)
    assert isinstance(
        build_dispatcher(no_credentials, app.state.session_factory),
        LoggingNotificationDispatcher,
    )


def test_dispatcher_composes_logging_and_fcm_when_configured(app: Any) -> None:
    configured = Settings(
        _env_file=None,
        fcm_enabled=True,
        fcm_credentials_path="/tmp/does-not-need-to-exist.json",
    )

    dispatcher = build_dispatcher(configured, app.state.session_factory)

    assert isinstance(dispatcher, CompositeNotificationDispatcher)
