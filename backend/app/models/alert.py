"""Generated awareness alerts (Phase 4).

An alert records that the system detected something worth telling the room about.
The idle engine creates ``type="idle"`` alerts; ``member_ids`` keeps every member
merged into one spatial cluster so a group breakdown produces a single alert.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKeyMixin


class Alert(UUIDPrimaryKeyMixin, Base):
    """A persisted, room-scoped alert."""

    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint("type IN ('idle')", name="type_valid"),
        Index("ix_alerts_room_type_created", "room_id", "type", "created_at"),
    )

    room_id: Mapped[UUID] = mapped_column(
        ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The member whose sample triggered detection. ``member_ids`` is the full set
    # after spatial aggregation (it always contains ``member_id``).
    member_id: Mapped[UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), nullable=False, index=True
    )
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    latitude: Mapped[float | None] = mapped_column(Double, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Double, nullable=True)
    member_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(Uuid), nullable=False, server_default=text("'{}'::uuid[]")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
