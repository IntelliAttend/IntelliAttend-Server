"""Backfill typed hardware columns from hardware_details JSON.

Revision ID: 0009
Revises: 0008
Create Date: 2026-06-24
"""

from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

STRING_COLS = [
    "os_name", "os_version", "firmware_version",
    "brand", "model", "motherboard_serial", "disk_serial",
    "cpu_id", "cpu_model", "cpu_arch",
    "storage_type",
    "mac_address", "network_wifi_mac", "network_ip",
    "screen_resolution",
]
INT_COLS = ["cpu_cores", "ram_gb"]
FLOAT_COLS = ["ram_total_gb", "storage_total_gb", "screen_size_inch"]


def upgrade() -> None:
    # Backfill string columns
    for col in STRING_COLS:
        op.execute(
            sa.text(
                f"UPDATE board_profiles SET {col} = hardware_details->>'{col}' "
                f"WHERE hardware_details IS NOT NULL AND {col} IS NULL"
            )
        )
    # Backfill integer columns
    for col in INT_COLS:
        op.execute(
            sa.text(
                f"UPDATE board_profiles SET {col} = (hardware_details->>'{col}')::int "
                f"WHERE hardware_details IS NOT NULL AND {col} IS NULL"
            )
        )
    # Backfill float columns
    for col in FLOAT_COLS:
        op.execute(
            sa.text(
                f"UPDATE board_profiles SET {col} = (hardware_details->>'{col}')::double precision "
                f"WHERE hardware_details IS NOT NULL AND {col} IS NULL"
            )
        )


def downgrade() -> None:
    pass
