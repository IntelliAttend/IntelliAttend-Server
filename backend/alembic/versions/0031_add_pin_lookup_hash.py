"""add pin_lookup_hash to faculty_pins

Revision ID: 0031_add_pin_lookup_hash
Revises: 0030_faculty_pins
Create Date: 2026-08-18
"""

import sqlalchemy as sa

from alembic import op

revision = "0031_add_pin_lookup_hash"
down_revision = "0030_faculty_pins"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "faculty_pins",
        sa.Column("pin_lookup_hash", sa.String(64), nullable=True),
    )
    op.create_index(
        "ix_faculty_pins_pin_lookup_hash",
        "faculty_pins",
        ["pin_lookup_hash"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_faculty_pins_pin_lookup_hash", table_name="faculty_pins")
    op.drop_column("faculty_pins", "pin_lookup_hash")
