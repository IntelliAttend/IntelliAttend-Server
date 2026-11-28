"""per-tenant authority topology

Stores which authority personas exist in an institution. A persona marked
absent contributes no rights of its own: its rights roll up to the nearest
active ancestor, ultimately the principal. No row means present, so tenants
that never configured a structure keep today's behaviour.

Revision ID: 0072_persona_presence
Revises: 0071_function_overrides
Create Date: 2026-11-23
"""

from alembic import op

revision = "0072_persona_presence"
down_revision = "0071_function_overrides"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS institution_persona_presence (
            institution_id  VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
            persona         VARCHAR(30) NOT NULL,
            present         BOOLEAN NOT NULL DEFAULT TRUE,
            updated_by      VARCHAR(128) NULL,
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (institution_id, persona)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_institution_persona_tenant "
        "ON institution_persona_presence (institution_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS institution_persona_presence")
