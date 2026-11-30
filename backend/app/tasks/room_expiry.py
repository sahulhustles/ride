"""Room TTL expiry background loop (Phase 4, AD-3)."""

from __future__ import annotations

import asyncio
import logging
from typing import cast

from fastapi import FastAPI

from app.core.config import Settings
from app.services.room_expiry import RoomExpiryService

logger = logging.getLogger(__name__)


async def room_expiry_loop(app: FastAPI) -> None:
    """Run :class:`RoomExpiryService` forever at the configured interval."""
    settings = cast(Settings, app.state.settings)
    service = RoomExpiryService(
        app.state.session_factory,
        settings,
        app.state.pubsub,
    )

    while True:
        try:
            await service.expire_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("room expiry scan failed")
        await asyncio.sleep(settings.room_expiry_scan_interval_seconds)
