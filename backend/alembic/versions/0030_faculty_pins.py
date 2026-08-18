"""add faculty_pins table

Revision ID: 0030_faculty_pins
Revises: 0029_add_lab_group_id
Create Date: 2026-08-18
"""

import sqlalchemy as sa

from alembic import op

revision = "0030_faculty_pins"
down_revision = "0029_add_lab_group_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "faculty_pins",
        sa.Column(
            "faculty_id",
            sa.String(128),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("pin_hash", sa.String(128), nullable=False),
        sa.Column("pin_salt", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.drop_table("faculty_pins")
