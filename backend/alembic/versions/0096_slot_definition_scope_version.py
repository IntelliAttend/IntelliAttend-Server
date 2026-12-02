"""Add scope and versioning to slot_definitions.

Revision ID: 0096_slot_definition_scope_version
Revises: 0095_board_profile_section
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0096_slot_definition_scope_version"
down_revision: str | None = "0095_board_profile_section"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("slot_definitions", sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"))
    op.add_column("slot_definitions", sa.Column("scope_id", sa.String(50), nullable=True))
    op.add_column("slot_definitions", sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("slot_definitions", sa.Column("status", sa.String(20), nullable=False, server_default="published"))
    op.add_column("slot_definitions", sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("slot_definitions", sa.Column("effective_from", sa.Date(), nullable=True))
    op.add_column("slot_definitions", sa.Column("source", sa.String(20), nullable=False, server_default="configured"))
    op.create_index("ix_slot_definitions_scope", "slot_definitions", ["institution_id", "scope_type", "scope_id"])


def downgrade() -> None:
    op.drop_index("ix_slot_definitions_scope", table_name="slot_definitions")
    op.drop_column("slot_definitions", "source")
    op.drop_column("slot_definitions", "effective_from")
    op.drop_column("slot_definitions", "version_no")
    op.drop_column("slot_definitions", "status")
    op.drop_column("slot_definitions", "is_default")
    op.drop_column("slot_definitions", "scope_id")
    op.drop_column("slot_definitions", "scope_type")
