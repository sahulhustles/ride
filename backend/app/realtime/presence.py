"""Presence tracking via Redis (Phase 3).

Tracks member last_seen_at via Redis keys with TTL.
Key pattern: ``room:{room_id}:presence:{member_id}``
Value: Unix timestamp (float) of last activity.
TTL: ``MEMBER_STALE_AFTER_SECONDS * 2`` so stale detection works even if
the key expires slightly after the threshold.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from redis.asyncio import Redis

from app.core.config import Settings


class PresenceManager:
    """Manages member presence (online/offline/stale) per room."""

    KEY_PREFIX = "room:"
    KEY_MIDDLE = ":presence:"

    # TTL = stale threshold * 2 (configurable via settings)
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self._redis = redis
        self._stale_after = settings.member_stale_after_seconds
        self._ttl = self._stale_after * 2

    def _key(self, room_id: UUID, member_id: UUID) -> str:
        return f"{self.KEY_PREFIX}{room_id}{self.KEY_MIDDLE}{member_id}"

    async def mark_online(self, room_id: UUID, member_id: UUID) -> None:
        """Mark a member as online (updates last_seen_at to now)."""
        now = time.time()
        await self._redis.setex(self._key(room_id, member_id), self._ttl, now)

    async def mark_offline(self, room_id: UUID, member_id: UUID) -> None:
        """Mark a member as offline (deletes the presence key)."""
        await self._redis.delete(self._key(room_id, member_id))

    async def update_activity(self, room_id: UUID, member_id: UUID) -> None:
        """Update last_seen_at to now (called on each message received)."""
        now = time.time()
        await self._redis.setex(self._key(room_id, member_id), self._ttl, now)

    async def get_last_seen(self, room_id: UUID, member_id: UUID) -> float | None:
        """Get the last_seen_at timestamp for a member, or None if not present."""
        val = await self._redis.get(self._key(room_id, member_id))
        return float(val) if val is not None else None

    async def get_room_presence(self, room_id: UUID) -> dict[UUID, float]:
        """Get all presence entries for a room.

        Returns dict of member_id -> last_seen_at (Unix timestamp).
        """
        pattern = f"{self.KEY_PREFIX}{room_id}{self.KEY_MIDDLE}*"
        cursor = 0
        result: dict[UUID, float] = {}
        while True:
            cursor, keys = await self._redis.scan(cursor, match=pattern, count=100)
            if keys:
                values = await self._redis.mget(keys)
                for key, val in zip(keys, values, strict=False):
                    if val is not None:
                        # Extract member_id from key: room:{room_id}:presence:{member_id}
                        key_str = key.decode() if isinstance(key, bytes) else key
                        parts = key_str.split(":")
                        if len(parts) == 4:
                            member_id = UUID(parts[3])
                            result[member_id] = float(val)
            if cursor == 0:
                break
        return result

    async def get_online_members(self, room_id: UUID) -> list[UUID]:
        """Get member IDs currently considered online (last_seen within threshold)."""
        now = time.time()
        presence = await self.get_room_presence(room_id)
        return [
            member_id
            for member_id, last_seen in presence.items()
            if now - last_seen <= self._stale_after
        ]

    async def get_stale_members(self, room_id: UUID) -> list[UUID]:
        """Get member IDs considered stale (exceeded threshold)."""
        now = time.time()
        presence = await self.get_room_presence(room_id)
        return [
            member_id
            for member_id, last_seen in presence.items()
            if now - last_seen > self._stale_after
        ]


@asynccontextmanager
async def lifespan_presence(redis: Redis, settings: Settings) -> AsyncIterator[PresenceManager]:
    """Context manager for PresenceManager lifecycle."""
    manager = PresenceManager(redis, settings)
    yield manager
