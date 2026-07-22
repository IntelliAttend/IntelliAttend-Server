"""Add section_id FK to resources table for proper section scoping.

Replaces the comma-separated allowed_sections text field with a proper
foreign key. When section_id is NULL, the resource is visible to all
sections of the given subject_code.

Revision ID: 0024
Revises: 0023
Create Date: 2026-07-11
"""

from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "resources",
        sa.Column(
            "section_id",
            sa.String(50),
            sa.ForeignKey("sections.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_resources_section_id",
        "resources",
        ["section_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_resources_section_id", table_name="resources")
    op.drop_column("resources", "section_id")
