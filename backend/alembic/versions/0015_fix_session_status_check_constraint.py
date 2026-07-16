"""Fix session status check constraint to match SessionStatus uppercase values.

Revision ID: 0015
Revises: 0014
Create Date: 2026-06-29
"""
from alembic import op


revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Drop old constraint first, update data, then add new constraint
    op.execute('ALTER TABLE attendance_sessions DROP CONSTRAINT ck_session_status')
    op.execute("UPDATE attendance_sessions SET status = 'IGNITING' WHERE status = 'igniting'")
    op.execute("UPDATE attendance_sessions SET status = 'ACTIVE' WHERE status = 'active'")
    op.execute("UPDATE attendance_sessions SET status = 'CLOSED' WHERE status IN ('completed', 'cancelled')")
    op.execute("UPDATE attendance_sessions SET status = 'IDLE' WHERE status = 'scheduled'")
    op.execute(
        "ALTER TABLE attendance_sessions ADD CONSTRAINT ck_session_status "
        "CHECK (status IN ('IDLE', 'PREPARING', 'IGNITING', 'ACTIVE', 'CLOSED'))"
    )


def downgrade() -> None:
    op.execute('ALTER TABLE attendance_sessions DROP CONSTRAINT ck_session_status')
    op.execute("UPDATE attendance_sessions SET status = 'active' WHERE status = 'ACTIVE'")
    op.execute("UPDATE attendance_sessions SET status = 'igniting' WHERE status = 'IGNITING'")
    op.execute("UPDATE attendance_sessions SET status = 'completed' WHERE status = 'CLOSED'")
    op.execute(
        "ALTER TABLE attendance_sessions ADD CONSTRAINT ck_session_status "
        "CHECK (status IN ('scheduled', 'igniting', 'active', 'completed', 'cancelled'))"
    )
