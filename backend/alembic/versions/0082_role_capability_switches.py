"""capability switches for super-admin-defined roles

Revision ID: 0082_role_capability_switches
Revises: 0081_dynamic_roles
Create Date: 2026-11-26

`role_capabilities` is keyed by the legacy persona. A custom role needs its own
switches so the operator can turn one capability off for that role alone.
"""

import sqlalchemy as sa

from alembic import op

revision = "0082_role_capability_switches"
down_revision = "0081_dynamic_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "role_capability_overrides",
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_key", sa.String(40), nullable=False),
        sa.Column("capability", sa.String(60), nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("institution_id", "role_key", "capability"),
    )
    op.create_index("ix_role_capability_role", "role_capability_overrides", ["institution_id", "role_key"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                "CREATE POLICY tenant_isolation ON role_capability_overrides FOR ALL USING ("
                "current_setting('app.current_platform', true) = 'true' "
                "OR institution_id = current_setting('app.current_institution_id', true))"
            )
        )
        bind.execute(sa.text("ALTER TABLE role_capability_overrides ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text("ALTER TABLE role_capability_overrides FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    op.drop_table("role_capability_overrides")
