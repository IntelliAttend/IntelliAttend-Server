"""per-persona capability overrides (who sees what in one tenant)

Revision ID: 0052_role_capabilities
Revises: 0051_period_grids
Create Date: 2026-11-09
"""

import sqlalchemy as sa

from alembic import op

revision = "0052_role_capabilities"
down_revision = "0051_period_grids"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "role_capabilities",
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("persona", sa.String(30), nullable=False),
        sa.Column("capability", sa.String(60), nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("institution_id", "persona", "capability"),
    )
    op.create_index("ix_role_capabilities_institution", "role_capabilities", ["institution_id"])


def downgrade() -> None:
    op.drop_index("ix_role_capabilities_institution", table_name="role_capabilities")
    op.drop_table("role_capabilities")
