"""editable subscription plan definitions

Stores operator-editable module sets, resource quotas and feature flags for
the canonical plan codes. No defaults are written: missing rows fall back to
the built-in presets.

Revision ID: 0075_editable_plans
Revises: 0074_permission_revocation
Create Date: 2026-11-24
"""

from alembic import op

revision = "0075_editable_plans"
down_revision = "0074_permission_revocation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS plan_definitions (
            code                VARCHAR(40) PRIMARY KEY,
            name                VARCHAR(120) NOT NULL,
                        description         VARCHAR(500) NULL,
            modules_json        TEXT NOT NULL DEFAULT '[]',
            quotas_json         TEXT NOT NULL DEFAULT '{}',
            feature_flags_json  TEXT NOT NULL DEFAULT '{}',
            is_active           BOOLEAN NOT NULL DEFAULT TRUE,
            updated_by          VARCHAR(128) NULL,
            updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS plan_definitions")
