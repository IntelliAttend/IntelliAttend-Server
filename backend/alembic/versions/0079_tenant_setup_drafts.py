"""staged configuration workspace for institution setup

Revision ID: 0079_tenant_setup_drafts
Revises: 0078_rls_customization_tables
Create Date: 2026-11-26
"""

import sqlalchemy as sa

from alembic import op

revision = "0079_tenant_setup_drafts"
down_revision = "0078_rls_customization_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenant_setup_drafts",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("mode", sa.String(20), nullable=False, server_default="new"),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("config_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("updated_by", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_tenant_setup_drafts_institution_id",
        "tenant_setup_drafts",
        ["institution_id"],
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                "CREATE POLICY tenant_isolation ON tenant_setup_drafts FOR ALL USING ("
                "current_setting('app.current_platform', true) = 'true' "
                "OR institution_id = current_setting('app.current_institution_id', true))"
            )
        )
        bind.execute(sa.text("ALTER TABLE tenant_setup_drafts ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text("ALTER TABLE tenant_setup_drafts FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    op.drop_table("tenant_setup_drafts")
