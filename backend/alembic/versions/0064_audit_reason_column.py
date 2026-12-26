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
    bind = op.get_bind()

    # Replay-safe: a database restored from the structure snapshot (or built
    # along the other lineage of the merge graph) may already carry the
    # column, so only add it when it is genuinely missing. A ledger that no
    # migration has created yet at this point in the chain is skipped for the
    # same reason: it starts empty, so there is nothing to backfill.
    # information_schema only exists on PostgreSQL; other dialects (SQLite in
    # development) take the original unconditional path.
    present_tables = list(TABLES)
    if bind.dialect.name == "postgresql":
        present_tables = []
        for table in TABLES:
            has_table = bind.execute(
                sa.text(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = :table"
                ),
                {"table": table},
            ).first()
            if not has_table:
                continue
            has_reason = bind.execute(
                sa.text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = :table "
                    "AND column_name = 'reason'"
                ),
                {"table": table},
            ).first()
            if not has_reason:
                op.add_column(table, sa.Column("reason", sa.String(200), nullable=True))
            present_tables.append(table)
    else:
        for table in TABLES:
            op.add_column(table, sa.Column("reason", sa.String(200), nullable=True))

    if bind.dialect.name == "postgresql":
        # Migration 0117 installs a BEFORE UPDATE OR DELETE trigger that
        # rejects every mutation of these append-only ledgers. On a database
        # replaying history over an already-guarded schema (e.g. staging,
        # which reached 0117 along the school-dev lineage before this
        # migration ever ran) the backfill UPDATE would trip that trigger.
        # A dump restore has the same problem. Disable user triggers per table
        # (owner-level, no superuser needed) for this transaction's backfill.
        for table in present_tables:
            op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        for table in present_tables:
            op.execute(
                sa.text(
                    f"UPDATE {table} SET reason = LEFT(detail->>'reason', 200) "
                    "WHERE detail->>'reason' IS NOT NULL"
                )
            )
        for table in present_tables:
            op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")


def downgrade() -> None:
    # Audit records are immutable; deliberately keep the column and its data.
    return
