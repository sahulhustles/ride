"""Offline store-and-forward location batch models."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator

from app.core.constants import MotionState


class LocationBatchItem(BaseModel):
    """One queued GPS sample uploaded after a dead zone."""

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    motion_state: MotionState = "unknown"
    accuracy_m: float | None = Field(default=None, ge=0)
    heading: float | None = Field(default=None, ge=0, lt=360)
    recorded_at: datetime

    @field_validator("recorded_at")
    @classmethod
    def _recorded_at_is_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("recorded_at must include a timezone")
        return value.astimezone(UTC)


class LocationBatchResponse(BaseModel):
    """Result of a batch upload."""

    accepted: int
    received_at: datetime
