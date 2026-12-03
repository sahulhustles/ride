"""Device token request/response models (Phase 5)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import Platform


class DeviceTokenRegisterRequest(BaseModel):
    """Register or refresh a push token for the calling member."""

    token: str = Field(min_length=1, max_length=4096)
    platform: Platform


class DeviceTokenResponse(BaseModel):
    """A stored push token."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    member_id: UUID
    token: str
    platform: Platform
    created_at: datetime
    last_seen_at: datetime
