"""fix slot_id type + add academic_year/semester to attendance_sessions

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
    # Fix slot_id: change from integer to string
    op.alter_column(
        "attendance_sessions",
        "slot_id",
        existing_type=sa.Integer(),
        type_=sa.String(50),
        nullable=True,
    )

    # Add academic_year and semester columns
    op.add_column(
        "attendance_sessions",
        sa.Column("academic_year", sa.String(9), nullable=True),
    )
    op.add_column(
        "attendance_sessions",
        sa.Column("semester", sa.String(20), nullable=True),
    )

    # Drop unused columns
    op.drop_column("attendance_sessions", "qr_secret")

    # Add index for semester-scoped queries
    op.create_index(
        "ix_sessions_academic_semester",
        "attendance_sessions",
        ["academic_year", "semester"],
    )


def downgrade() -> None:
    op.drop_index("ix_sessions_academic_semester", table_name="attendance_sessions")
    op.drop_column("attendance_sessions", "semester")
    op.drop_column("attendance_sessions", "academic_year")
    op.alter_column(
        "attendance_sessions",
        "slot_id",
        existing_type=sa.String(50),
        type_=sa.Integer(),
        nullable=True,
    )
    op.add_column(
        "attendance_sessions",
        sa.Column("qr_secret", sa.String(128), nullable=True),
    )
