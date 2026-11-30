"""Redis pub/sub integration for cross-worker WebSocket fan-out (Phase 3).

Each FastAPI worker subscribes to a Redis channel per room
(pattern: ``room:{room_id}:updates``). When a location/status/presence event
arrives, it's published to Redis. Every worker receives the message and
broadcasts to its local connections, ensuring fan-out works across multiple
backend instances.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from redis.asyncio import Redis
from redis.asyncio.client import PubSub

if TYPE_CHECKING:
    from app.realtime.connection_manager import ConnectionManager

logger = logging.getLogger(__name__)


class PubSubManager:
    """Handles Redis pub/sub for room messages."""

    CHANNEL_PREFIX = "room:"
    CHANNEL_SUFFIX = ":updates"

    def __init__(self, redis: Redis, connection_manager: ConnectionManager) -> None:
        self._redis = redis
        self._manager = connection_manager
        self._pubsub: PubSub | None = None
        self._subscriptions: dict[str, int] = {}
        self._listen_task: asyncio.Task[None] | None = None
        self._stopped = False

    @staticmethod
    def _channel(room_id: UUID) -> str:
        return f"{PubSubManager.CHANNEL_PREFIX}{room_id}{PubSubManager.CHANNEL_SUFFIX}"

    async def start(self) -> None:
        """Create the pub/sub object and start listening if already subscribed.

        ``redis-py``'s ``listen()`` returns immediately when the pub/sub object
        has no subscriptions, so the listener must only be started *after* the
        first ``subscribe()`` call. ``subscribe()`` handles that itself; this
        method exists so callers can opt into explicit lifecycle management.
        """
        if self._pubsub is None:
            self._pubsub = self._redis.pubsub()
        self._stopped = False
        self._ensure_listener()
        logger.info("PubSubManager started")

    def _ensure_listener(self) -> None:
        """Start the listener task if there is work for it and it is not running."""
        if self._stopped or not self._subscriptions:
            return
        if self._listen_task is None or self._listen_task.done():
            self._listen_task = asyncio.create_task(self._listen())

    async def _stop_listener(self) -> None:
        if self._listen_task is None:
            return
        self._listen_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._listen_task
        self._listen_task = None

    async def stop(self) -> None:
        """Stop the background listener and close pubsub."""
        self._stopped = True
        await self._stop_listener()
        if self._pubsub is not None:
            await self._pubsub.aclose()
            self._pubsub = None
        self._subscriptions.clear()
        logger.info("PubSubManager stopped")

    async def subscribe(self, room_id: UUID) -> None:
        """Subscribe to a room's channel, ref-counting local connections.

        The first subscriber for a room issues the Redis ``SUBSCRIBE``; further
        connections in the same room only bump the reference count.
        """
        if self._pubsub is None:
            self._pubsub = self._redis.pubsub()
        channel = self._channel(room_id)
        count = self._subscriptions.get(channel, 0)
        if count == 0:
            await self._pubsub.subscribe(channel)
            logger.debug("Subscribed to %s", channel)
        self._subscriptions[channel] = count + 1
        self._ensure_listener()

    async def unsubscribe(self, room_id: UUID) -> None:
        """Release one local subscription, unsubscribing when the last one goes."""
        channel = self._channel(room_id)
        count = self._subscriptions.get(channel, 0)
        if count <= 1:
            self._subscriptions.pop(channel, None)
            if self._pubsub is not None and count == 1:
                await self._pubsub.unsubscribe(channel)
                logger.debug("Unsubscribed from %s", channel)
        else:
            self._subscriptions[channel] = count - 1
        if not self._subscriptions:
            await self._stop_listener()

    async def publish(
        self,
        room_id: UUID,
        message_type: str,
        payload: dict[str, Any],
        sender_id: UUID | None = None,
    ) -> int:
        """Publish a message to a room's channel.

        The message includes the sender_id so workers can exclude the sender
        from local broadcasts (the sender already has the data).
        """
        channel = self._channel(room_id)
        message: dict[str, Any] = {
            "type": message_type,
            "room_id": str(room_id),
            "payload": self._serialize(payload),
            "sender_id": str(sender_id) if sender_id else None,
        }
        # Publish to Redis; all workers (including this one) will receive it
        return await self._redis.publish(channel, json.dumps(message))

    @staticmethod
    def _serialize(obj: Any) -> Any:
        """Recursively convert UUIDs/datetimes to JSON-safe values."""
        if isinstance(obj, UUID):
            return str(obj)
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, dict):
            return {k: PubSubManager._serialize(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [PubSubManager._serialize(v) for v in obj]
        return obj

    async def _listen(self) -> None:
        """Background task: listen for messages and forward to ConnectionManager."""
        assert self._pubsub is not None
        try:
            async for message in self._pubsub.listen():
                if message["type"] != "message":
                    continue
                try:
                    data = json.loads(message["data"])
                    await self._handle_message(data)
                except Exception as e:
                    logger.exception("Failed to handle pub/sub message: %s", e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("Pub/sub listener crashed: %s", e)

    async def _handle_message(self, data: dict[str, Any]) -> None:
        """Dispatch a received message to local connections."""
        message_type = data.get("type")
        payload = data.get("payload", {})
        sender_id_str = data.get("sender_id")

        sender_id = UUID(sender_id_str) if sender_id_str else None

        # Room id travels in the envelope; fall back to the payload for
        # backwards compatibility with older publishers.
        room_id_str = data.get("room_id") or payload.get("room_id")
        room_id = UUID(room_id_str) if room_id_str else None

        if room_id is None:
            logger.warning("Received message without room_id: %s", data)
            return

        # Broadcast locally, excluding the sender
        await self._manager.broadcast_to_others(
            room_id,
            sender_id,
            {
                "type": message_type,
                "payload": payload,
            },
        )


@asynccontextmanager
async def lifespan_pubsub(
    redis: Redis, connection_manager: ConnectionManager
) -> AsyncIterator[PubSubManager]:
    """Context manager for PubSubManager lifecycle."""
    manager = PubSubManager(redis, connection_manager)
    await manager.start()
    try:
        yield manager
    finally:
        await manager.stop()
