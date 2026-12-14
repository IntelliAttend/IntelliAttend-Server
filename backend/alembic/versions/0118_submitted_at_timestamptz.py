"""Item 1: align attendance_sessions.submitted_at with the ORM.

The column was created as TIMESTAMP WITHOUT TIME ZONE while the ORM and all
writers treat it as a UTC instant. Existing naive values are interpreted as
UTC, not as the server's local timezone.

Revision ID: 0118_submitted_at_timestamptz
Revises: 0117_platform_audit_immutability
"""

from alembic import op

revision = "0118_submitted_at_timestamptz"
down_revision = "0117_platform_audit_immutability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE attendance_sessions
        ALTER COLUMN submitted_at TYPE timestamptz
        USING submitted_at AT TIME ZONE 'UTC'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE attendance_sessions
        ALTER COLUMN submitted_at TYPE timestamp without time zone
        USING submitted_at AT TIME ZONE 'UTC'
        """
    )
