"""tag tap events with their source (device or admin simulation)

Revision ID: 0056_simulated_tap_source
Revises: 0055_card_lifecycle_and_seed
Create Date: 2026-11-27
"""

import sqlalchemy as sa

from alembic import op

revision = "0056_simulated_tap_source"
down_revision = "0055_card_lifecycle_and_seed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rfid_tap_events",
        sa.Column("source", sa.String(20), nullable=False, server_default="DEVICE"),
    )
    op.create_index("ix_rfid_tap_events_source", "rfid_tap_events", ["source"])


def downgrade() -> None:
    op.drop_index("ix_rfid_tap_events_source", table_name="rfid_tap_events")
    op.drop_column("rfid_tap_events", "source")
