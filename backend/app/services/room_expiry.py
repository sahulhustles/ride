"""TTL-driven room expiry (Phase 4, AD-3).

The scan closes every room whose ``expires_at`` has passed, wipes its location
samples (privacy), and publishes a ``room_expired`` event so connected clients
learn about it. It never uses socket presence: riders may be in a dead zone.
"""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.time import utcnow
from app.realtime.pubsub import PubSubManager
from app.repositories.room import RoomRepository

logger = logging.getLogger(__name__)


class RoomExpiryService:
    """One-shot expiry scan; the background loop calls this repeatedly."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        pubsub: PubSubManager | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._pubsub = pubsub

    async def expire_once(self) -> list[UUID]:
        """Close expired rooms and return their ids."""
        now = utcnow()
        expired: list[UUID] = []

        async with self._session_factory() as session:
            repository = RoomRepository(session)
            rooms = await repository.list_expired(now)
            for room in rooms:
                room.closed_at = now
                await repository.wipe_location_data(room.id)
                await repository.wipe_device_tokens(room.id)
                expired.append(room.id)
            if rooms:
                await session.commit()

        if expired:
            logger.info("closed %d expired room(s)", len(expired))
            if self._pubsub is not None:
                for room_id in expired:
                    await self._pubsub.publish(
                        room_id,
                        "room_expired",
                        {"room_id": str(room_id), "closed_at": now.isoformat()},
                    )
        return expired
