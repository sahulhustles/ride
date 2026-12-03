"""Push device tokens registered by room members (Phase 5, AD-6/AD-9).

Tokens are scoped to a ``Member`` row, so guests and organizers both register their
own devices. They are deleted when the room closes or expires; no push identifier
survives a room.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKeyMixin


class DeviceToken(UUIDPrimaryKeyMixin, Base):
    """One push token for one member's device."""

    __tablename__ = "device_tokens"
    __table_args__ = (
        CheckConstraint(
            "platform IN ('android', 'ios', 'web')",
            name="platform_valid",
        ),
        UniqueConstraint("member_id", "token", name="uq_device_tokens_member_token"),
        Index("ix_device_tokens_token", "token"),
    )

    member_id: Mapped[UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token: Mapped[str] = mapped_column(Text, nullable=False)
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
