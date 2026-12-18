"""Arm tenant RLS on employee tables created after the 0066 policy migration.

Revision ID: e8a9b0c1d2e3
Revises: e7a8b9c0d1e2
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "e8a9b0c1d2e3"
down_revision = "e7a8b9c0d1e2"
branch_labels = None
depends_on = None

TABLES = (
    "employees",
    "employee_employment_events",
    "employee_onboarding_invitations",
    "employee_onboarding_questions",
    "employee_master_options",
    "employee_salary_structures",
    "employee_statutory_configs",
    "phone_otp_challenges",
)


def _has_policy(table: str) -> bool:
    bind = op.get_bind()
    return bool(
        bind.execute(
            sa.text(
                "SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                "WHERE c.relname = :t AND p.polname = 'tenant_isolation'"
            ),
            {"t": table},
        ).first()
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TABLES:
        exists = bind.execute(sa.text("SELECT to_regclass(:t)"), {"t": table}).first()
        if not exists:
            continue
        if not _has_policy(table):
            bind.execute(
                sa.text(
                    f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ("
                    "current_setting('app.current_platform', true) = 'true' "
                    "OR institution_id = current_setting('app.current_institution_id', true))"
                )
            )
        bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TABLES:
        bind.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
