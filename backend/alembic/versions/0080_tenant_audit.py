"""tenant-scoped audit ledger for people management

Revision ID: 0080_tenant_audit
Revises: 0079_tenant_setup_drafts
Create Date: 2026-11-26
"""

import sqlalchemy as sa

from alembic import op

revision = "0080_tenant_audit"
down_revision = "0079_tenant_setup_drafts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenant_audit_events",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "institution_id", sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("target_id", sa.String(128), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tenant_audit_institution", "tenant_audit_events", ["institution_id"])
    op.create_index("ix_tenant_audit_action", "tenant_audit_events", ["action"])
    op.create_index("ix_tenant_audit_target", "tenant_audit_events", ["target_id"])
    op.create_index("ix_tenant_audit_created", "tenant_audit_events", ["created_at"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                "CREATE POLICY tenant_isolation ON tenant_audit_events FOR ALL USING ("
                "current_setting('app.current_platform', true) = 'true' "
                "OR institution_id = current_setting('app.current_institution_id', true))"
            )
        )
        bind.execute(sa.text("ALTER TABLE tenant_audit_events ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text("ALTER TABLE tenant_audit_events FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    op.drop_table("tenant_audit_events")
