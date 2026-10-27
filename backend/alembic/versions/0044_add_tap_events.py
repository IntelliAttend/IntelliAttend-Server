"""add bus_tap_events: geotagged append-only tap log

bus_boardings is an upsert (one row per card per trip; IN flips to
OUT), so it cannot hold entry AND exit locations separately. This log
keeps every real tap with the phone-filled lat/lng at relay time — the
companion app's map shows which card boarded/alighted at which spot.

Replay contract: TransportService.record_tap only appends for
"boarded"/"alighted"; "duplicate" offline replays return early and
never touch this table (idempotent). UID only (AGENTS rule 1).

Revision ID: 0043_tap_events
Revises: 0042_transport
Create Date: 2026-10-18
"""

from alembic import op
import sqlalchemy as sa

revision = "0044_tap_events"
down_revision = "0043_transport"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bus_tap_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("trip_id", sa.BigInteger(), sa.ForeignKey("bus_trips.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_id", sa.BigInteger(), sa.ForeignKey("bus_devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("card_uid", sa.String(32), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("lat", sa.Double(), nullable=True),
        sa.Column("lng", sa.Double(), nullable=True),
        sa.Column("detected_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_bus_tap_events_trip_id", "bus_tap_events", ["trip_id"])
    op.create_index("ix_bus_tap_events_device_id", "bus_tap_events", ["device_id"])
    op.create_index("ix_bus_tap_events_card_uid", "bus_tap_events", ["card_uid"])
    op.create_index("ix_bus_tap_events_received_at", "bus_tap_events", ["received_at"])


def downgrade() -> None:
    op.drop_table("bus_tap_events")
