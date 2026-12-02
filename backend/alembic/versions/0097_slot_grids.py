"""Add slot_grids table and grid_id to slot_definitions.

Revision ID: 0097_slot_grids
Revises: 0096_slot_definition_scope_version
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0097_slot_grids"
down_revision: str | None = "0096_slot_definition_scope_version"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "slot_grids",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"),
        sa.Column("scope_id", sa.String(50), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(20), nullable=False, server_default="published"),
        sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("source", sa.String(20), nullable=False, server_default="configured"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_unique_constraint("uq_slot_grids_inst_code", "slot_grids", ["institution_id", "code"])
    op.create_index("ix_slot_grids_scope", "slot_grids", ["institution_id", "scope_type", "scope_id"])

    op.add_column(
        "slot_definitions",
        sa.Column("grid_id", sa.String(64), sa.ForeignKey("slot_grids.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_slot_definitions_grid", "slot_definitions", ["grid_id"])


def downgrade() -> None:
    op.drop_index("ix_slot_definitions_grid", table_name="slot_definitions")
    op.drop_column("slot_definitions", "grid_id")
    op.drop_index("ix_slot_grids_scope", table_name="slot_grids")
    op.drop_constraint("uq_slot_grids_inst_code", "slot_grids", type_="unique")
    op.drop_table("slot_grids")
