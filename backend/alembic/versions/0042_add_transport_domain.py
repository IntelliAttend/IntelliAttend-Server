"""add transport domain: bus_devices, bus_trips, bus_boardings, bus_positions

Bus attendance MVP (TRANSPORT_ARCHITECTURE.md §4, milestone M1).
Taps dedupe by (trip_id, card_uid) — offline replay from the BusUnit
must be idempotent. Positions are append-only; GPS comes from the
phone app (BLE-triggered), never through the ESP32 (no GPS hardware).

All timestamps UTC (SwiftType discipline per migrations 0040/0041).

Revision ID: 0042_transport
Revises: 0041_fix_tz
Create Date: 2026-10-18
"""

from alembic import op
import sqlalchemy as sa

revision = "0042_transport"
down_revision = "0041_fix_tz"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bus_devices",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("device_uid", sa.String(48), nullable=False),
        sa.Column("pairing_secret_hash", sa.String(255), nullable=False),
        sa.Column("label", sa.String(80), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column(
            "active_trip_id", sa.BigInteger(), nullable=True
        ),  # FK added after bus_trips exists
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_bus_devices_device_uid", "bus_devices", ["device_uid"], unique=True)

    op.create_table(
        "bus_trips",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "device_id",
            sa.BigInteger(),
            sa.ForeignKey("bus_devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="ACTIVE"),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_bus_trips_device_id", "bus_trips", ["device_id"])

    op.create_foreign_key(
        "fk_bus_devices_active_trip", "bus_devices", "bus_trips",
        ["active_trip_id"], ["id"], ondelete="SET NULL",
    )

    op.create_table(
        "bus_boardings",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "trip_id",
            sa.BigInteger(),
            sa.ForeignKey("bus_trips.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("card_uid", sa.String(32), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False, server_default="IN"),
        sa.Column("detected_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("device_generated_at_ms", sa.BigInteger(), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("trip_id", "card_uid", name="uq_boardings_trip_card"),
    )
    op.create_index("ix_bus_boardings_trip_id", "bus_boardings", ["trip_id"])
    op.create_index("ix_bus_boardings_card_uid", "bus_boardings", ["card_uid"])
    op.create_index("ix_bus_boardings_received_at", "bus_boardings", ["received_at"])

    op.create_table(
        "bus_positions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "device_id",
            sa.BigInteger(),
            sa.ForeignKey("bus_devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "trip_id",
            sa.BigInteger(),
            sa.ForeignKey("bus_trips.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source", sa.String(12), nullable=False, server_default="phone"),
        sa.Column("lat", sa.Double(), nullable=False),
        sa.Column("lng", sa.Double(), nullable=False),
        sa.Column("speed_kph", sa.Double(), nullable=True),
        sa.Column("hdop", sa.Double(), nullable=True),
        sa.Column("sats", sa.Integer(), nullable=True),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_bus_positions_device_id", "bus_positions", ["device_id"])


def downgrade() -> None:
    op.drop_table("bus_positions")
    op.drop_table("bus_boardings")
    op.drop_constraint("fk_bus_devices_active_trip", "bus_devices", type_="foreignkey")
    op.drop_index("ix_bus_trips_device_id", table_name="bus_trips")
    op.drop_table("bus_trips")
    op.drop_index("ix_bus_devices_device_uid", table_name="bus_devices")
    op.drop_table("bus_devices")
