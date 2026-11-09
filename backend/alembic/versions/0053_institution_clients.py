"""client surfaces per tenant (mobile vs web vs board, primary order)

Revision ID: 0053_institution_clients
Revises: 0052_role_capabilities
Create Date: 2026-11-09
"""

import sqlalchemy as sa

from alembic import op

revision = "0053_institution_clients"
down_revision = "0052_role_capabilities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "institution_clients",
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("client_code", sa.String(30), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("5")),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("institution_id", "client_code"),
    )
    op.create_index("ix_institution_clients_tenant", "institution_clients", ["institution_id"])


def downgrade() -> None:
    op.drop_index("ix_institution_clients_tenant", table_name="institution_clients")
    op.drop_table("institution_clients")
