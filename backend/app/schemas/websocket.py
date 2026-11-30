"""WebSocket message schemas (Phase 3)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.constants import MotionState


class WebSocketLocationMessage(BaseModel):
    """Incoming location update from a mobile client."""

    member_id: UUID
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    motion_state: MotionState = "unknown"
    accuracy_m: float | None = Field(default=None, ge=0)
    heading: float | None = Field(default=None, ge=0, lt=360)
    recorded_at: datetime


class WebSocketStatusMessage(BaseModel):
    """Incoming status broadcast from a mobile client."""

    member_id: UUID
    status_type: Literal["stuck", "wait", "coffee", "restroom"]
    sent_at: datetime


class WebSocketPresenceMessage(BaseModel):
    """Outbound presence update (online/offline), including the member's role."""

    member_id: UUID
    online: bool
    last_seen_at: datetime | None = None
    role: str | None = None


class WebSocketMessage(BaseModel):
    """Discriminated union of all WS message types (server → client)."""

    type: Literal["location", "status", "presence", "error", "ack"]
    payload: (
        WebSocketLocationMessage
        | WebSocketStatusMessage
        | WebSocketPresenceMessage
        | dict[str, Any]
    )
