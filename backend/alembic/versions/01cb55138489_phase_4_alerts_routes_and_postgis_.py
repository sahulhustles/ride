"""phase 4 alerts routes and postgis geometry

Revision ID: 01cb55138489
Revises: e89468803efa
Create Date: 2026-11-29 19:08:34.803514

Adds:
* the PostGIS extension (idempotent);
* a derived ``location_samples.geom`` geography point, backfilled from lat/lng
  and kept in sync by a trigger (AD-4);
* the ``routes`` table with a geography LineString and GIST index;
* the ``alerts`` table for the idle-detection engine.
"""

from __future__ import annotations

from collections.abc import Sequence

import geoalchemy2
import sqlalchemy as sa
from alembic import op

revision: str = "01cb55138489"
down_revision: str | None = "e89468803efa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    op.create_table(
        "routes",
        sa.Column("room_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("point_count", sa.Integer(), nullable=False),
        sa.Column(
            "geom",
            geoalchemy2.types.Geography(
                geometry_type="LINESTRING",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeogFromText",
                name="geography",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["room_id"], ["rooms.id"], name=op.f("fk_routes_room_id_rooms"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_routes")),
    )
    op.create_index("ix_routes_geom", "routes", ["geom"], unique=False, postgresql_using="gist")
    op.create_index(op.f("ix_routes_room_id"), "routes", ["room_id"], unique=False)

    op.create_table(
        "alerts",
        sa.Column("room_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("latitude", sa.Double(), nullable=True),
        sa.Column("longitude", sa.Double(), nullable=True),
        sa.Column(
            "member_ids",
            sa.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'::uuid[]"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("type IN ('idle')", name=op.f("ck_alerts_type_valid")),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name=op.f("fk_alerts_member_id_members"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["room_id"], ["rooms.id"], name=op.f("fk_alerts_room_id_rooms"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alerts")),
    )
    op.create_index(op.f("ix_alerts_member_id"), "alerts", ["member_id"], unique=False)
    op.create_index(op.f("ix_alerts_room_id"), "alerts", ["room_id"], unique=False)
    op.create_index(
        "ix_alerts_room_type_created", "alerts", ["room_id", "type", "created_at"], unique=False
    )

    op.add_column(
        "location_samples",
        sa.Column(
            "geom",
            geoalchemy2.types.Geography(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeogFromText",
                name="geography",
            ),
            nullable=True,
        ),
    )
    op.execute(
        """
        UPDATE location_samples
        SET geom = ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography
        WHERE geom IS NULL
        """
    )
    op.alter_column("location_samples", "geom", nullable=False)
    op.create_index(
        "ix_location_samples_geom",
        "location_samples",
        ["geom"],
        unique=False,
        postgresql_using="gist",
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION location_samples_sync_geom()
        RETURNS trigger AS $$
        BEGIN
            NEW.geom := ST_SetSRID(
                ST_MakePoint(NEW.longitude, NEW.latitude), 4326
            )::geography;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_location_samples_sync_geom
        BEFORE INSERT OR UPDATE OF latitude, longitude ON location_samples
        FOR EACH ROW EXECUTE FUNCTION location_samples_sync_geom()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_location_samples_sync_geom ON location_samples")
    op.execute("DROP FUNCTION IF EXISTS location_samples_sync_geom()")
    op.drop_index(
        "ix_location_samples_geom", table_name="location_samples", postgresql_using="gist"
    )
    op.drop_column("location_samples", "geom")
    op.drop_index("ix_alerts_room_type_created", table_name="alerts")
    op.drop_index(op.f("ix_alerts_room_id"), table_name="alerts")
    op.drop_index(op.f("ix_alerts_member_id"), table_name="alerts")
    op.drop_table("alerts")
    op.drop_index(op.f("ix_routes_room_id"), table_name="routes")
    op.drop_index("ix_routes_geom", table_name="routes", postgresql_using="gist")
    op.drop_table("routes")
