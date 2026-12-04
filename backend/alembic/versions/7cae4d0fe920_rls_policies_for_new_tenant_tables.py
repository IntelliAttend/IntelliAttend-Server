"""Ensure RLS tenant_isolation policy exists on every tenant-owned table.

Newer tables (admission_batches, authority_documents, calendar_*, exam_series,
exam_sessions) were added after migration 0066 and never received the policy,
so they had row-level security disabled and were readable across tenants.
This migration re-applies the 0066 logic to any table that carries
institution_id but lacks the tenant_isolation policy.
"""

import sqlalchemy as sa

from alembic import op

revision = "7cae4d0fe920"
down_revision = "0100_fee_instalments"
branch_labels = None
depends_on = None

NEW_POLICY = "tenant_isolation"
OLD_POLICY = "role_scoped_access"

POLICY_SQL = """
CREATE POLICY {policy} ON {table} FOR ALL
USING (
    current_setting('app.current_platform', true) = 'true'
    OR institution_id = current_setting('app.current_institution_id', true)
)
"""


def _tenant_tables_without_policy(connection):
    rows = connection.execute(
        sa.text(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' "
            "AND EXISTS (SELECT 1 FROM information_schema.columns "
            "            WHERE table_schema = 'public' AND table_name = c.relname "
            "              AND column_name = 'institution_id') "
            "AND NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c2 ON c2.oid = p.polrelid "
            "                WHERE c2.relname = c.relname AND p.polname = 'tenant_isolation') "
            "ORDER BY c.relname"
        )
    ).all()
    return [r[0] for r in rows]


def upgrade() -> None:
    bind = op.get_bind()
    for table in _tenant_tables_without_policy(bind):
        bind.execute(sa.text(f"DROP POLICY IF EXISTS {OLD_POLICY} ON {table}"))
        bind.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {table}"))
        bind.execute(sa.text(POLICY_SQL.format(policy=NEW_POLICY, table=table)))
        bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        bind.execute(
            sa.text(f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_id ON {table} (institution_id)")
        )


def downgrade() -> None:
    bind = op.get_bind()
    for table in _tenant_tables_without_policy(bind):
        bind.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {table}"))
        bind.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
