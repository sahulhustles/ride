"""GPS samples.

``latitude``/``longitude`` stay the source of truth; Phase 4 adds a derived
``geography(Point, 4326)`` column kept in sync by a database trigger (AD-4).
``motion_state`` was added in Phase 3 (AD-5).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from geoalchemy2 import Geography
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Text,
    desc,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LocationSample(Base):
    """A single location report from a member (append-only)."""

    __tablename__ = "location_samples"
    __table_args__ = (
        CheckConstraint(
            "motion_state IN ('still', 'in_vehicle', 'moving', 'unknown')",
            name="ck_location_samples_motion_state_valid",
        ),
        # Supports ``DISTINCT ON (member_id) ... ORDER BY recorded_at DESC``.
        Index("ix_location_samples_member_recorded", "member_id", desc("recorded_at")),
        Index("ix_location_samples_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), nullable=False, index=True
    )
    latitude: Mapped[float] = mapped_column(Double, nullable=False)
    longitude: Mapped[float] = mapped_column(Double, nullable=False)
    accuracy_m: Mapped[float | None] = mapped_column(Double, nullable=True)
    heading: Mapped[float | None] = mapped_column(Double, nullable=True)
    motion_state: Mapped[str] = mapped_column(Text, nullable=False, server_default="unknown")
    # Derived by the ``location_samples_sync_geom`` trigger on insert/update.
    geom: Mapped[Any] = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False), nullable=False
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
