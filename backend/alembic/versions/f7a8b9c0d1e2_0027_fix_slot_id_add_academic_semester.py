"""add academic_year/semester to attendance_sessions

Revision ID: f7a8b9c0d1e2
Revises: edace3c6f24d
Create Date: 2026-07-26
"""

from alembic import op
import sqlalchemy as sa

revision = "f7a8b9c0d1e2"
down_revision = "edace3c6f24d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "attendance_sessions",
        sa.Column("academic_year", sa.String(9), nullable=True),
    )
    op.add_column(
        "attendance_sessions",
        sa.Column("semester", sa.String(20), nullable=True),
    )
    op.create_index(
        "ix_sessions_academic_semester",
        "attendance_sessions",
        ["academic_year", "semester"],
    )


def downgrade() -> None:
    op.drop_index("ix_sessions_academic_semester", table_name="attendance_sessions")
    op.drop_column("attendance_sessions", "semester")
    op.drop_column("attendance_sessions", "academic_year")
