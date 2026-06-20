"""Add typed hardware columns to board_profiles.

Revision ID: 0006
Revises: 111785052de9
Create Date: 2026-06-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # OS & System
    op.add_column("board_profiles", sa.Column("os_name", sa.String(50), nullable=True))
    op.add_column("board_profiles", sa.Column("os_version", sa.String(100), nullable=True))
    op.add_column("board_profiles", sa.Column("firmware_version", sa.String(50), nullable=True))

    # Hardware Identity
    op.add_column("board_profiles", sa.Column("brand", sa.String(50), nullable=True))
    op.add_column("board_profiles", sa.Column("model", sa.String(100), nullable=True))
    op.add_column("board_profiles", sa.Column("motherboard_serial", sa.String(100), nullable=True))
    op.add_column("board_profiles", sa.Column("disk_serial", sa.String(100), nullable=True))

    # CPU
    op.add_column("board_profiles", sa.Column("cpu_id", sa.String(100), nullable=True))
    op.add_column("board_profiles", sa.Column("cpu_model", sa.String(200), nullable=True))
    op.add_column("board_profiles", sa.Column("cpu_cores", sa.SmallInteger, nullable=True))
    op.add_column("board_profiles", sa.Column("cpu_arch", sa.String(20), nullable=True))

    # Memory
    op.add_column("board_profiles", sa.Column("ram_gb", sa.SmallInteger, nullable=True))
    op.add_column("board_profiles", sa.Column("ram_total_gb", sa.Float, nullable=True))

    # Storage
    op.add_column("board_profiles", sa.Column("storage_type", sa.String(20), nullable=True))
    op.add_column("board_profiles", sa.Column("storage_total_gb", sa.Float, nullable=True))

    # Network
    op.add_column("board_profiles", sa.Column("mac_address", sa.String(20), nullable=True))
    op.add_column("board_profiles", sa.Column("network_wifi_mac", sa.String(20), nullable=True))
    op.add_column("board_profiles", sa.Column("network_ip", sa.String(45), nullable=True))

    # Display
    op.add_column("board_profiles", sa.Column("screen_resolution", sa.String(20), nullable=True))
    op.add_column("board_profiles", sa.Column("screen_size_inch", sa.Float, nullable=True))
    op.add_column("board_profiles", sa.Column("touch_capable", sa.Boolean, nullable=True))

    # Last-known telemetry
    op.add_column("board_profiles", sa.Column("cpu_load_percent", sa.Float, nullable=True))
    op.add_column("board_profiles", sa.Column("memory_usage_mb", sa.Integer, nullable=True))
    op.add_column("board_profiles", sa.Column("storage_free_gb", sa.Float, nullable=True))
    op.add_column("board_profiles", sa.Column("ram_free_gb", sa.Float, nullable=True))
    op.add_column("board_profiles", sa.Column("network_latency_ms", sa.Integer, nullable=True))


def downgrade() -> None:
    cols = [
        "os_name", "os_version", "firmware_version",
        "brand", "model", "motherboard_serial", "disk_serial",
        "cpu_id", "cpu_model", "cpu_cores", "cpu_arch",
        "ram_gb", "ram_total_gb",
        "storage_type", "storage_total_gb",
        "mac_address", "network_wifi_mac", "network_ip",
        "screen_resolution", "screen_size_inch", "touch_capable",
        "cpu_load_percent", "memory_usage_mb", "storage_free_gb", "ram_free_gb", "network_latency_ms",
    ]
    for col in cols:
        op.drop_column("board_profiles", col)
