"""permission revocation epoch

When an authority binding is revoked, the user's permission_revoked_at is
stamped. authorize() compares it with the token issued-at time and denies any
token minted before the revocation — no waiting for token expiry.

Revision ID: 0074_permission_revocation
Revises: 0073_org_structure
Create Date: 2026-11-24
"""

from alembic import op

revision = "0074_permission_revocation"
down_revision = "0073_org_structure"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS permission_revoked_at TIMESTAMPTZ NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_users_permission_revoked ON users (permission_revoked_at)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS permission_revoked_at")
