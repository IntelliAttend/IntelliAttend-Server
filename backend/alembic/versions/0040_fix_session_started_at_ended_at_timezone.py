"""fix session started_at/ended_at timezone

The timezone fix in session_engine.py (removing .replace(tzinfo=None)) means
datetime.now(UTC) now correctly stores UTC offsets. But existing sessions have
raw UTC values mislabeled with +00 (or +05:30 if the old bug already shifted
them). This migration normalizes all timestamps to IST (+05:30) for display
consistency.

Revision ID: 0040_fix_session_timezone
Revises: 0039_create_institution_holidays
Create Date: 2026-09-13
"""

from alembic import op
from sqlalchemy import text

revision = "0040_fix_session_timezone"
down_revision = "0039_create_institution_holidays"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # EXTRACT(timezone FROM timestamptz) returns offset in seconds from UTC.
    # +00:00 (UTC) = 0, +05:30 (IST) = 19800.
    # Only shift rows that have 0 offset (i.e. raw UTC mislabeled as +00).
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET started_at = started_at + interval '5 hours 30 minutes'
            WHERE started_at IS NOT NULL
              AND extract(timezone FROM started_at) = 0
            """
        )
    )
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET ended_at = ended_at + interval '5 hours 30 minutes'
            WHERE ended_at IS NOT NULL
              AND extract(timezone FROM ended_at) = 0
            """
        )
    )


def downgrade() -> None:
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET started_at = started_at - interval '5 hours 30 minutes'
            WHERE started_at IS NOT NULL
              AND extract(timezone FROM started_at) = 19800
            """
        )
    )
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET ended_at = ended_at - interval '5 hours 30 minutes'
            WHERE ended_at IS NOT NULL
              AND extract(timezone FROM ended_at) = 19800
            """
        )
    )
