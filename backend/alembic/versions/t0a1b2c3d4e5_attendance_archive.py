"""ATTENDANCE-006: preserve attendance when a deterministic session is reopened.

Revision ID: t0a1b2c3d4e5
Revises: 0102_drop_legacy_exam_check
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "t0a1b2c3d4e5"
# school-dev's live head (ID-card/RFID + examination line). Our four new
# migrations are reparented so staging upgrades FORWARD from 0102 only —
# never replays the old baseline over existing tables.
down_revision = "0102_drop_legacy_exam_check"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attendance_records_archive",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=True),
        sa.Column("device_id", sa.String(100), nullable=True),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("scanned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_attendance_archive_session_id",
        "attendance_records_archive",
        ["session_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_attendance_archive_session_id", "attendance_records_archive")
    op.drop_table("attendance_records_archive")
