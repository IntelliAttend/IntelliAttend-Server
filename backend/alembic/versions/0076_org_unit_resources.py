"""link organizational units to business resources

A node can represent a real department/section/team. Linking it lets the
central gate filter rows, not just deny the call: an HOD scoped to Computer
Science sees only rows whose department resolves inside that subtree.

Revision ID: 0076_org_unit_resources
Revises: 0075_editable_plans
Create Date: 2026-11-24
"""

from alembic import op

revision = "0076_org_unit_resources"
down_revision = "0075_editable_plans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE org_units ADD COLUMN IF NOT EXISTS resource_type VARCHAR(30) NULL")
    op.execute("ALTER TABLE org_units ADD COLUMN IF NOT EXISTS resource_id VARCHAR(60) NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_org_unit_resource ON org_units (institution_id, resource_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_org_unit_resource")
    op.execute("ALTER TABLE org_units DROP COLUMN IF EXISTS resource_id")
    op.execute("ALTER TABLE org_units DROP COLUMN IF EXISTS resource_type")
