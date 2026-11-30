"""GPX route and route-progress models."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RouteImportRequest(BaseModel):
    """Import a GPX document (sent as JSON text to avoid multipart deps)."""

    name: str = Field(min_length=1, max_length=120)
    gpx: str = Field(min_length=1)


class RouteResponse(BaseModel):
    """A stored route."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    room_id: UUID
    name: str
    created_at: datetime
    point_count: int


class MemberProgress(BaseModel):
    """A member's fraction along the route (0.0 start, 1.0 finish)."""

    member_id: UUID
    progress: float


class RouteGap(BaseModel):
    """Distance along the route between two consecutive members."""

    ahead_member_id: UUID
    behind_member_id: UUID
    ahead_progress: float
    behind_progress: float
    gap_meters: float
