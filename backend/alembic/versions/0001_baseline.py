"""baseline

Revision ID: 0001
Revises:
Create Date: 2026-11-29

Phase 1 has no tables yet. This empty baseline proves the async Alembic chain works
and gives Phase 2 a single parent revision to build on.
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No-op baseline."""


def downgrade() -> None:
    """No-op baseline."""
