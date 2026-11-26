"""extend tenant RLS to the customization tables added after 0066

Revision ID: 0078_rls_customization_tables
Revises: 0077_module_seats
Create Date: 2026-11-26

0066 enumerated the tables that existed at that revision. Every customization
table added afterwards still carries `institution_id` but has no policy, so the
database backstop covers only half the control plane. This migration applies
the same tenant policy to those tables, idempotently.
"""

import sqlalchemy as sa

from alembic import op

revision = "0078_rls_customization_tables"
down_revision = "0077_module_seats"
branch_labels = None
depends_on = None

POLICY = "tenant_isolation"

# Tables introduced by 0068-0077 (plus the setup drafts added with the wizard).
# Only tables that actually carry institution_id are touched.
CUSTOMIZATION_TABLES = [
    "institution_function_overrides",
    "institution_persona_presence",
    "institution_roles",
    "institution_role_permissions",
    "institution_settings",
    "module_seats",
    "org_assignments",
    "org_units",
    "role_bundles",
    "tenant_setup_drafts",
    "user_capability_overrides",
    "user_roles",
]


def _has_tenant_column(bind, table: str) -> bool:
    return (
        bind.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=:t AND column_name='institution_id'"
            ),
            {"t": table},
        ).first()
        is not None
    )


def _has_policy(bind, table: str) -> bool:
    return (
        bind.execute(
            sa.text(
                "SELECT 1 FROM pg_policies WHERE schemaname='public' "
                "AND tablename=:t AND policyname=:p"
            ),
            {"t": table, "p": POLICY},
        ).first()
        is not None
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":  # SQLite test harness
        return
    for table in CUSTOMIZATION_TABLES:
        if not _has_tenant_column(bind, table):
            continue
        if not _has_policy(bind, table):
            bind.execute(
                sa.text(
                    f"CREATE POLICY {POLICY} ON {table} FOR ALL USING ("
                    "current_setting('app.current_platform', true) = 'true' "
                    "OR institution_id = current_setting('app.current_institution_id', true))"
                )
            )
        bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        bind.execute(
            sa.text(
                f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_id "
                f"ON {table} (institution_id)"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in CUSTOMIZATION_TABLES:
        if _has_policy(bind, table):
            bind.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY} ON {table}"))
