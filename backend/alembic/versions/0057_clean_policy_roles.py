"""remove unsupported roles (staff) from existing zone policies

Revision ID: 0057_clean_policy_roles
Revises: 0056_simulated_tap_source
Create Date: 2026-11-27

Only unsupported role strings are removed. Other roles, time windows, priority,
version and enabled state are untouched. Re-running the migration is harmless.
"""

import json

import sqlalchemy as sa

from alembic import op

from app.modules.rfid.roles import filter_supported_roles

revision = "0057_clean_policy_roles"
down_revision = "0056_simulated_tap_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    rows = connection.execute(
        sa.text("SELECT id, allowed_roles FROM rfid_access_policies WHERE allowed_roles IS NOT NULL")
    ).fetchall()
    for row in rows:
        raw = row.allowed_roles
        if isinstance(raw, (str, bytes)):
            raw = json.loads(raw)
        cleaned = filter_supported_roles(list(raw or []))
        if cleaned == list(raw or []):
            continue
        connection.execute(
            sa.text("UPDATE rfid_access_policies SET allowed_roles = CAST(:roles AS JSON) WHERE id = :id"),
            {"roles": json.dumps(cleaned), "id": row.id},
        )


def downgrade() -> None:
    # Removed invalid values are not restored: they were never valid roles.
    return
