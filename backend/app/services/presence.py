"""Client-facing presence queries.

Presence is tracked in Redis by ``PresenceManager`` (Phase 3). This service joins
that ephemeral data with the durable room membership so clients get one entry per
member, including members who have never connected.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.principal import Principal
from app.realtime.presence import PresenceManager
from app.repositories.member import MemberRepository
from app.schemas.presence import PresenceEntry
from app.services.access import get_accessible_room


class PresenceService:
    """Reads Redis presence data for a room the caller may access."""

    def __init__(self, session: AsyncSession, redis: Redis, settings: Settings) -> None:
        self._session = session
        self._presence = PresenceManager(redis, settings)
        self._settings = settings

    async def list_presence(self, room_id: UUID, principal: Principal) -> list[PresenceEntry]:
        """Return presence for every member of the room.

        A member with no Redis key has never connected (or disconnected cleanly):
        they are offline with ``last_seen_at=None`` and are not stale. A member
        whose last activity is older than the stale threshold is offline and
        ``is_stale=True``.
        """
        await get_accessible_room(self._session, room_id, principal)
        members = await MemberRepository(self._session).list_by_room(room_id)
        last_seen_by_member = await self._presence.get_room_presence(room_id)

        now = time.time()
        threshold = self._settings.member_stale_after_seconds
        entries: list[PresenceEntry] = []
        for member in members:
            last_seen = last_seen_by_member.get(member.id)
            if last_seen is None:
                entries.append(
                    PresenceEntry(
                        member_id=member.id,
                        display_name=member.display_name,
                        online=False,
                        last_seen_at=None,
                        is_stale=False,
                    )
                )
                continue

            online = now - last_seen <= threshold
            entries.append(
                PresenceEntry(
                    member_id=member.id,
                    display_name=member.display_name,
                    online=online,
                    last_seen_at=datetime.fromtimestamp(last_seen, tz=UTC),
                    is_stale=not online,
                )
            )
        return entries
