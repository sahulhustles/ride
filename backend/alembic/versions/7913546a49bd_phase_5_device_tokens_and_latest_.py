"""phase 5 device tokens and latest location index

Revision ID: 7913546a49bd
Revises: 01cb55138489
Create Date: 2026-11-30 15:17:52.121679

Adds:
* the ``device_tokens`` table for FCM/APNs push registration (AD-6/AD-9);
* a ``(member_id, recorded_at DESC)`` index backing the last-known-position
  query's ``DISTINCT ON`` lookup.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7913546a49bd"
down_revision: str | None = "01cb55138489"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "device_tokens",
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "platform IN ('android', 'ios', 'web')",
            name=op.f("ck_device_tokens_platform_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name=op.f("fk_device_tokens_member_id_members"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_tokens")),
        sa.UniqueConstraint("member_id", "token", name="uq_device_tokens_member_token"),
    )
    op.create_index(
        op.f("ix_device_tokens_member_id"),
        "device_tokens",
        ["member_id"],
        unique=False,
    )
    op.create_index("ix_device_tokens_token", "device_tokens", ["token"], unique=False)
    op.create_index(
        "ix_location_samples_member_recorded",
        "location_samples",
        ["member_id", sa.literal_column("recorded_at DESC")],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_location_samples_member_recorded", table_name="location_samples")
    op.drop_index("ix_device_tokens_token", table_name="device_tokens")
    op.drop_index(op.f("ix_device_tokens_member_id"), table_name="device_tokens")
    op.drop_table("device_tokens")
