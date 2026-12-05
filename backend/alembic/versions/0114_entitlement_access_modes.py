"""F2 Step 3: three-state module access and entitlement version.

`enabled` is retained for legacy readers but kept strictly in sync with
`access_mode == 'active'` by a CHECK constraint, so an unmigrated gate fails
closed on writes during grace_read_only. `entitlement_version` is bumped in
the same transaction as any entitlement change.

Revision ID: 0114_entitlement_access_modes
Revises: 0113_child_table_tenant_scope
"""

import sqlalchemy as sa

from alembic import op

revision = "0114_entitlement_access_modes"
down_revision = "0113_child_table_tenant_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "institutions",
        sa.Column("entitlement_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "institution_modules",
        sa.Column(
            "access_mode",
            sa.String(length=20),
            nullable=False,
            server_default="active",
        ),
    )
    op.execute(
        "UPDATE institution_modules SET access_mode = "
        "CASE WHEN enabled THEN 'active' ELSE 'disabled' END"
    )
    op.execute(
        """
        ALTER TABLE institution_modules ADD CONSTRAINT ck_institution_modules_access_mode
        CHECK (access_mode IN ('active','grace_read_only','disabled'))
        """
    )
    op.execute(
        """
        ALTER TABLE institution_modules ADD CONSTRAINT ck_institution_modules_enabled_sync
        CHECK (enabled = (access_mode = 'active'))
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_institution_modules_access_mode "
        "ON institution_modules (institution_id, access_mode)"
    )


def downgrade() -> None:
    op.drop_index("ix_institution_modules_access_mode", table_name="institution_modules")
    op.drop_constraint("ck_institution_modules_enabled_sync", "institution_modules", type_="check")
    op.drop_constraint("ck_institution_modules_access_mode", "institution_modules", type_="check")
    op.drop_column("institution_modules", "access_mode")
    op.drop_column("institutions", "entitlement_version")
