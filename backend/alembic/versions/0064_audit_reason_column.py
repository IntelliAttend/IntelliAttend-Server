"""Add an explicit reason column to both append-only audit ledgers.

Revision ID: 0064_audit_reason_column
Revises: 0063_institution_admin
Create Date: 2026-11-28

Stage B. Existing rows are preserved; where a reason was stored in the detail
JSON it is copied into the new column. Downgrade leaves the column in place
(audit history is append-only).
"""

import sqlalchemy as sa
from alembic import op

revision = "0064_audit_reason_column"
down_revision = "0063_institution_admin"
branch_labels = None
depends_on = None

TABLES = ("platform_audit_events", "idcard_configuration_audit")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("reason", sa.String(200), nullable=True))

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in TABLES:
            op.execute(
                sa.text(
                    f"UPDATE {table} SET reason = LEFT(detail->>'reason', 200) "
                    "WHERE detail->>'reason' IS NOT NULL"
                )
            )


def downgrade() -> None:
    # Audit records are immutable; deliberately keep the column and its data.
    return
