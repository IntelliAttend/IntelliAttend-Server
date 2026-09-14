"""fix session timestamps: UTC values mislabeled as IST

Root cause: Old code did datetime.now(UTC).replace(tzinfo=None), producing naive
UTC datetimes. PostgreSQL (session TZ=Asia/Kolkata) interpreted them as IST,
storing them with +05:30 offset. Result: all timestamps are 5.5 hours behind
reality.

Fix: Re-interpret the numeric value as UTC by stripping the incorrect IST label
and storing with UTC offset. PG then displays correct IST times.

Example: stored "09:40:10+05:30" (wrong) → "09:40:10+00:00" (correct UTC)
         → displayed as "15:10:10+05:30" (correct IST)

Revision ID: 0041_fix_timestamps_utc_mislabeled_as_ist
Revises: 0040_fix_session_timezone
Create Date: 2026-09-14
"""

from alembic import op
from sqlalchemy import text

revision = "0041_fix_timestamps_utc_mislabeled_as_ist"
down_revision = "0040_fix_session_timezone"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Step 1: Fix attendance_sessions.started_at and ended_at
    # AT TIME ZONE 'Asia/Kolkata' strips the +05:30 label, returning naive "09:40:10"
    # AT TIME ZONE 'UTC' re-interprets it as UTC, storing "09:40:10+00:00"
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET started_at = started_at AT TIME ZONE 'Asia/Kolkata' AT TIME ZONE 'UTC'
            WHERE started_at IS NOT NULL
              AND extract(timezone FROM started_at) = 19800
            """
        )
    )
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET ended_at = ended_at AT TIME ZONE 'Asia/Kolkata' AT TIME ZONE 'UTC'
            WHERE ended_at IS NOT NULL
              AND extract(timezone FROM ended_at) = 19800
            """
        )
    )

    # Step 2: Fix created_at too (same bug)
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET created_at = created_at AT TIME ZONE 'Asia/Kolkata' AT TIME ZONE 'UTC'
            WHERE created_at IS NOT NULL
              AND extract(timezone FROM created_at) = 19800
            """
        )
    )

    # Step 3: Fix attendance_records.scanned_at (same bug pattern)
    op.execute(
        text(
            """
            UPDATE attendance_records
            SET scanned_at = scanned_at AT TIME ZONE 'Asia/Kolkata' AT TIME ZONE 'UTC'
            WHERE scanned_at IS NOT NULL
              AND extract(timezone FROM scanned_at) = 19800
            """
        )
    )


def downgrade() -> None:
    # Reverse: treat current UTC values as IST and add offset
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET started_at = started_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata'
            WHERE started_at IS NOT NULL
              AND extract(timezone FROM started_at) = 0
            """
        )
    )
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET ended_at = ended_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata'
            WHERE ended_at IS NOT NULL
              AND extract(timezone FROM ended_at) = 0
            """
        )
    )
    op.execute(
        text(
            """
            UPDATE attendance_sessions
            SET created_at = created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata'
            WHERE created_at IS NOT NULL
              AND extract(timezone FROM created_at) = 0
            """
        )
    )
    op.execute(
        text(
            """
            UPDATE attendance_records
            SET scanned_at = scanned_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata'
            WHERE scanned_at IS NOT NULL
              AND extract(timezone FROM scanned_at) = 0
            """
        )
    )
