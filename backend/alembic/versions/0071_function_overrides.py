"""per-tenant function switches

A module toggle (institution_modules) controls a whole capability area and a
client toggle (institution_clients) controls an app. This table adds the
finest level: switch one function inside one app on or off for one tenant.

Absence of a row is the default (module effective + client enabled). An
explicit row with enabled=false is the kill switch.

Revision ID: 0071_function_overrides
Revises: 0070_institution_metadata
Create Date: 2026-11-23
"""

from alembic import op

revision = "0071_function_overrides"
down_revision = "0070_institution_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS institution_function_overrides (
            id              VARCHAR(40) PRIMARY KEY,
            institution_id  VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
            client_code     VARCHAR(30) NOT NULL,
            function_code   VARCHAR(60) NOT NULL,
            enabled         BOOLEAN NOT NULL DEFAULT TRUE,
            updated_by      VARCHAR(128) NULL,
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_institution_function_override "
        "ON institution_function_overrides (institution_id, client_code, function_code)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_institution_function_override_tenant "
        "ON institution_function_overrides (institution_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS institution_function_overrides")
