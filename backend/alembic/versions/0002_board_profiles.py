"""Add board_profiles table and extend user role constraint.

Revision ID: 0002
Revises: 0001
Create Date: 2026-06-19
"""

from alembic import op
import sqlalchemy as sa


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role"
    )
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK "
        "(role IN ('student', 'faculty', 'admin', 'super_admin', 'board'))"
    )

    op.create_table(
        "board_profiles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("room_id", sa.String(50), nullable=True),
        sa.Column("device_name", sa.String(150), nullable=True),
        sa.Column("hardware_fingerprint", sa.String(255), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["room_id"], ["rooms.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("board_profiles")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role")
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK "
        "(role IN ('student', 'faculty', 'admin', 'super_admin'))"
    )
