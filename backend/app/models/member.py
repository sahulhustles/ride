"""Room membership — user members and account-less guests (AD-1)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKeyMixin


class Member(UUIDPrimaryKeyMixin, Base):
    """A rider inside a room.

    ``user_id`` is null for guests; ``guest_id`` is null for user members. The partial
    unique index allows many guest rows (null ``user_id``) per room while preventing a
    user from joining the same room twice.

    ``role`` is ``organizer`` for the room creator's member row and ``member`` for
    everyone else (see ``app.core.constants.Role``).
    """

    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("room_id", "guest_id", name="uq_members_room_guest"),
        Index(
            "uq_members_room_user",
            "room_id",
            "user_id",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
        ),
    )

    room_id: Mapped[UUID] = mapped_column(
        ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    guest_id: Mapped[UUID | None] = mapped_column(nullable=True)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'member'"))
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
