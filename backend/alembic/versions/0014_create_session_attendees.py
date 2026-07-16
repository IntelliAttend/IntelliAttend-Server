"""Create session_attendees table for board attendance submission.

Revision ID: 0014
Revises: 0013
Create Date: 2026-06-29
"""
from alembic import op
import sqlalchemy as sa


revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "session_attendees",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("attendance_sessions.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True),
        sa.Column("student_name", sa.String(255), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'PRESENT'")),
        sa.Column("recorded_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("session_id", "student_id", name="uq_session_attendee"),
    )


def downgrade() -> None:
    op.drop_table("session_attendees")
