"""Named GPX routes for a room (Phase 4, AD-4).

The geometry is stored as ``geography(LineString, 4326)`` so progress and gap
calculations can use PostGIS linear referencing directly.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from geoalchemy2 import Geography
from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKeyMixin


class Route(UUIDPrimaryKeyMixin, Base):
    """A room's planned route, imported from GPX."""

    __tablename__ = "routes"
    __table_args__ = (Index("ix_routes_geom", "geom", postgresql_using="gist"),)

    room_id: Mapped[UUID] = mapped_column(
        ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    point_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # ``WKBElement`` at runtime; kept as ``Any`` so inserts may pass ``WKTElement``.
    geom: Mapped[Any] = mapped_column(
        Geography(geometry_type="LINESTRING", srid=4326, spatial_index=False),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
