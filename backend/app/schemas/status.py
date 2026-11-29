"""Status broadcast request/response models."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.constants import StatusType


class StatusCreateRequest(BaseModel):
    """Broadcast one of the one-tap status signals."""

    type: StatusType


class StatusResponse(BaseModel):
    """A status event, active until ``expires_at``."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    room_id: UUID
    member_id: UUID
    type: StatusType
    sent_at: datetime
    expires_at: datetime
