"""organizational tree, role bundles and scoped assignments

Additive foundation for scoped, composable authority. No existing row is
changed; institutions without org units keep the persona-based behaviour.

Revision ID: 0073_org_structure
Revises: 0072_persona_presence
Create Date: 2026-11-23
"""

from alembic import op

revision = "0073_org_structure"
down_revision = "0072_persona_presence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS org_units (
            id              VARCHAR(40) PRIMARY KEY,
            institution_id  VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
            parent_id       VARCHAR(40) NULL REFERENCES org_units(id) ON DELETE CASCADE,
            code            VARCHAR(60) NOT NULL,
            name            VARCHAR(160) NOT NULL,
            kind            VARCHAR(30) NOT NULL DEFAULT 'unit',
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_org_unit_code ON org_units (institution_id, code)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_org_unit_parent ON org_units (parent_id)")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS role_bundles (
            id                 VARCHAR(40) PRIMARY KEY,
            institution_id     VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
            code               VARCHAR(60) NOT NULL,
            name               VARCHAR(160) NOT NULL,
            capabilities_json  TEXT NOT NULL DEFAULT '[]',
            is_system          BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_role_bundle_code ON role_bundles (institution_id, code)")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS org_assignments (
            id              VARCHAR(40) PRIMARY KEY,
            institution_id  VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
            user_id         VARCHAR(40) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            org_unit_id     VARCHAR(40) NOT NULL REFERENCES org_units(id) ON DELETE CASCADE,
            bundle_id       VARCHAR(40) NOT NULL REFERENCES role_bundles(id) ON DELETE CASCADE,
            inherit         BOOLEAN NOT NULL DEFAULT TRUE,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_org_assignment "
        "ON org_assignments (institution_id, user_id, org_unit_id, bundle_id)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_org_assignment_user ON org_assignments (user_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS org_assignments")
    op.execute("DROP TABLE IF EXISTS role_bundles")
    op.execute("DROP TABLE IF EXISTS org_units")
