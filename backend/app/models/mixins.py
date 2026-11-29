"""Reusable model mixins."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import Uuid
from sqlalchemy.orm import Mapped, mapped_column


class UUIDPrimaryKeyMixin:
    """UUID primary key generated client-side (portable across databases)."""

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
