"""WebSocket endpoint for realtime communication (Phase 3).

Route: ``WebSocket /api/v1/ws/rooms/{room_id}``

Auth: Bearer token via query param ``token=`` (simpler for browser clients;
mobile can also use it). Validates via ``get_current_principal``.

Message formats (JSON):

* Client -> Server:
  - Location: ``{"type": "location", "payload": WebSocketLocationMessage}``
  - Status: ``{"type": "status", "payload": WebSocketStatusMessage}``
  - Ping: ``{"type": "ping"}`` (heartbeat)

* Server -> Client:
  - Location: ``{"type": "location", "payload": {...}}``
  - Status: ``{"type": "status", "payload": {...}}``
  - Presence: ``{"type": "presence", "payload": WebSocketPresenceMessage}``
  - Error: ``{"type": "error", "payload": {"code": "...", "message": "..."}}``
  - Ack: ``{"type": "ack", "payload": {"message_id": "...", "status": "ok"}}``
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, WebSocketException, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.principal import GuestPrincipal, Principal, UserPrincipal
from app.core.time import utcnow
from app.realtime.connection_manager import connection_manager
from app.realtime.presence import PresenceManager
from app.realtime.pubsub import PubSubManager
from app.schemas.websocket import (
    WebSocketLocationMessage,
    WebSocketPresenceMessage,
    WebSocketStatusMessage,
)
from app.services.access import get_accessible_room
from app.services.realtime import RealtimeService

logger = logging.getLogger(__name__)

ws_router = APIRouter()

# How often to send a heartbeat ping to detect dead connections
HEARTBEAT_INTERVAL = 30  # seconds
# How long to wait for any frame from the client before considering it dead
HEARTBEAT_TIMEOUT = 10  # seconds


async def authenticate_websocket(
    websocket: WebSocket,
    room_id: UUID,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    token: str,
) -> tuple[Principal, UUID, str]:
    """Validate the token and ensure the principal can access the room.

    Returns ``(principal, member_id, role)``.
    """
    from app.core.security import ExpiredTokenError, InvalidTokenError, decode_token

    try:
        payload = decode_token(token, settings)
    except ExpiredTokenError as exc:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="token_expired",
        ) from exc
    except InvalidTokenError as exc:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="invalid_token",
        ) from exc

    # We need a DB session to verify the principal against the room
    async with session_factory() as session:
        from app.repositories.member import MemberRepository
        from app.repositories.room import RoomRepository
        from app.repositories.user import UserRepository

        principal: Principal
        if payload.kind == "user":
            user = await UserRepository(session).get_by_id(payload.subject)
            if user is None:
                raise WebSocketException(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="account_not_found",
                )
            principal = UserPrincipal(
                user_id=user.id,
                email=user.email,
                display_name=user.display_name,
            )
        else:
            if payload.room_id is None:
                raise WebSocketException(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="guest_token_missing_room",
                )

            member = await MemberRepository(session).get_by_room_and_guest(
                payload.room_id, payload.subject
            )
            if member is None or member.guest_id is None:
                raise WebSocketException(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="guest_session_invalid",
                )

            room = await RoomRepository(session).get_by_id(payload.room_id)
            if room is None or room.closed_at is not None or room.expires_at <= utcnow():
                raise WebSocketException(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="room_not_accessible",
                )

            principal = GuestPrincipal(
                member_id=member.id,
                guest_id=member.guest_id,
                room_id=payload.room_id,
                display_name=member.display_name,
                role=member.role,
            )

        # Verify room access (same logic as HTTP endpoints)
        room = await get_accessible_room(session, room_id, principal)

        # For guests, the token's room must match the requested room
        if isinstance(principal, GuestPrincipal) and principal.room_id != room_id:
            raise WebSocketException(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="room_scope_mismatch",
            )

        # For users, they must be a member of the requested room
        if isinstance(principal, UserPrincipal):
            member = await MemberRepository(session).get_by_room_and_user(
                room_id, principal.user_id
            )
            if member is None:
                raise WebSocketException(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="not_a_member",
                )
            # member_id for the user is their Member row id
            member_id = member.id
            role = member.role
        else:
            member_id = principal.member_id
            role = principal.role

    return principal, member_id, role


@ws_router.websocket("/ws/rooms/{room_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    room_id: UUID,
    token: str = Query(..., description="Bearer token (user or guest JWT)"),
) -> None:
    """WebSocket endpoint for realtime location, status, and presence."""
    settings: Settings = websocket.app.state.settings
    session_factory = websocket.app.state.session_factory
    redis: Redis = websocket.app.state.redis

    # Authenticate before accepting
    principal, member_id, role = await authenticate_websocket(
        websocket, room_id, session_factory, settings, token
    )

    # Accept the connection
    await websocket.accept()

    # Initialize managers
    pubsub: PubSubManager = websocket.app.state.pubsub
    await pubsub.subscribe(room_id)

    presence = PresenceManager(redis, settings)
    await presence.mark_online(room_id, member_id)

    service = RealtimeService(
        session_factory,
        settings,
        dispatcher=websocket.app.state.alert_dispatcher,
        pubsub=pubsub,
    )

    # Register connection
    connection_manager.connect(room_id, member_id, websocket)

    # Publish presence online event to other workers/clients
    await pubsub.publish(
        room_id,
        "presence",
        WebSocketPresenceMessage(
            member_id=member_id,
            online=True,
            last_seen_at=utcnow(),
            role=role,
        ).model_dump(),
        sender_id=member_id,
    )

    logger.info("WS connected: room=%s member=%s principal=%s", room_id, member_id, principal.kind)

    # Send initial presence snapshot to the new connection, including roles.
    from app.repositories.member import MemberRepository

    async with session_factory() as session:
        members = await MemberRepository(session).list_by_room(room_id)
    role_by_member = {member.id: member.role for member in members}

    room_presence = await presence.get_room_presence(room_id)
    for m_id, last_seen in room_presence.items():
        if m_id != member_id:
            await websocket.send_json(
                {
                    "type": "presence",
                    "payload": WebSocketPresenceMessage(
                        member_id=m_id,
                        online=True,
                        last_seen_at=datetime.fromtimestamp(last_seen, tz=UTC),
                        role=role_by_member.get(m_id),
                    ).model_dump(mode="json"),
                }
            )

    # Heartbeat: ping periodically and close the socket if the client has been
    # silent for too long. Only the main receive loop reads from the socket, so
    # there is no competing ``receive_json()`` call here.
    last_activity = time.monotonic()

    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            if time.monotonic() - last_activity > HEARTBEAT_INTERVAL + HEARTBEAT_TIMEOUT:
                logger.info("WS heartbeat timeout: member=%s room=%s", member_id, room_id)
                await websocket.close(code=status.WS_1001_GOING_AWAY)
                return
            await websocket.send_json({"type": "ping"})

    heartbeat_task = asyncio.create_task(heartbeat())

    try:
        while True:
            # Receive message
            data = await websocket.receive_json()
            last_activity = time.monotonic()
            msg_type = data.get("type")

            if msg_type == "ping":
                # Client-initiated ping; respond with pong
                await websocket.send_json({"type": "pong"})
                continue

            if msg_type == "pong":
                # Server-initiated ping response; nothing to do
                continue

            if msg_type == "location":
                # Validate and process location
                try:
                    loc_payload = WebSocketLocationMessage(**data["payload"])
                except Exception:
                    err = {
                        "type": "error",
                        "payload": {"code": "validation_error", "message": "bad location"},
                    }
                    await websocket.send_json(err)
                    continue

                # Update presence
                await presence.update_activity(room_id, member_id)

                # Persist the sample (capped to the newest N per member) and
                # run the idle detector over the member's recent history.
                await service.record_location(
                    room_id=room_id,
                    member_id=member_id,
                    sample=loc_payload,
                )

                # Publish to Redis for cross-worker fan-out
                await pubsub.publish(
                    room_id,
                    "location",
                    {
                        **loc_payload.model_dump(),
                        "room_id": str(room_id),
                        "member_id": str(member_id),
                        "role": role,
                    },
                    sender_id=member_id,
                )

            elif msg_type == "status":
                # Validate and process status
                try:
                    status_payload = WebSocketStatusMessage(**data["payload"])
                except Exception:
                    err = {
                        "type": "error",
                        "payload": {"code": "validation_error", "message": "bad status"},
                    }
                    await websocket.send_json(err)
                    continue

                # Update presence
                await presence.update_activity(room_id, member_id)

                # Persist the status event
                event = await service.record_status(
                    room_id=room_id,
                    member_id=member_id,
                    message=status_payload,
                )

                # Publish to Redis
                await pubsub.publish(
                    room_id,
                    "status",
                    {
                        "id": str(event.id),
                        "room_id": str(room_id),
                        "member_id": str(member_id),
                        "status_type": status_payload.status_type,
                        "sent_at": event.sent_at.isoformat(),
                        "expires_at": event.expires_at.isoformat(),
                        "role": role,
                    },
                    sender_id=member_id,
                )

            else:
                err = {
                    "type": "error",
                    "payload": {
                        "code": "unknown_message_type",
                        "message": f"unknown type: {msg_type}",
                    },
                }
                await websocket.send_json(err)

    except WebSocketDisconnect:
        logger.info("WS disconnected: room=%s member=%s", room_id, member_id)
    except Exception as e:
        logger.exception("WS error: room=%s member=%s error=%s", room_id, member_id, e)
    finally:
        heartbeat_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await heartbeat_task

        # Clean up
        connection_manager.disconnect(room_id, member_id)
        await presence.mark_offline(room_id, member_id)

        # Publish offline presence
        await pubsub.publish(
            room_id,
            "presence",
            WebSocketPresenceMessage(
                member_id=member_id,
                online=False,
                last_seen_at=utcnow(),
                role=role,
            ).model_dump(),
            sender_id=member_id,
        )

        await pubsub.unsubscribe(room_id)
        logger.info("WS cleanup done: room=%s member=%s", room_id, member_id)
