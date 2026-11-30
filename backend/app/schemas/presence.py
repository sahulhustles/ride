"""Presence response models."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class PresenceEntry(BaseModel):
    """Current presence of one room member."""

    member_id: UUID
    display_name: str
    online: bool
    last_seen_at: datetime | None
    is_stale: bool
