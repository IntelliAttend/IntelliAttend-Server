"""per-person module seat licences

Revision ID: 0077_module_seats
Revises: 0076_org_unit_resources
Create Date: 2026-11-25
"""

from alembic import op

revision = "0077_module_seats"
down_revision = "0076_org_unit_resources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS module_seats (
            institution_id VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
            user_id         VARCHAR(40) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            module_code     VARCHAR(40) NOT NULL,
            assigned_by     VARCHAR(128) NULL,
            assigned_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (institution_id, user_id, module_code)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_module_seat_user ON module_seats (user_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_module_seat_user")
    op.execute("DROP TABLE IF EXISTS module_seats")
