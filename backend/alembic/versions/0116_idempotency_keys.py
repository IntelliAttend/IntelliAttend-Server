"""Edge case #1: tenant-scoped idempotency keys for mutating endpoints.

Revision ID: 0116_idempotency_keys
Revises: 0115_academic_term_lifecycle
"""

import sqlalchemy as sa

from alembic import op

revision = "0116_idempotency_keys"
down_revision = "0115_academic_term_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idempotency_keys",
        sa.Column("institution_id", sa.String(length=20), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("endpoint", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("institution_id", "key", "endpoint"),
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation ON idempotency_keys FOR ALL
        USING (
            current_setting('app.current_platform', true) = 'true'
            OR institution_id = current_setting('app.current_institution_id', true)
        )
        """
    )
    op.execute("ALTER TABLE idempotency_keys ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE idempotency_keys FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON idempotency_keys")
    op.drop_table("idempotency_keys")
