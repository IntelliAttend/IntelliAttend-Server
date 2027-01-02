"""E2E onboarding & RBAC fixes: slug/id width, support sessions, admission_clerk backfill.

Revision ID: qa0133_e2e_onboarding_and_rbac_fixes
Revises: qa0132_reconcile_schema_drift
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "qa0133_e2e_onboarding_and_rbac_fixes"
down_revision = "qa0132_reconcile_schema_drift"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()

    # Save RLS policy definitions for tables we'll alter, then drop them.
    policy_rows = bind.execute(sa.text(
        "SELECT schemaname, tablename, policyname, cmd, permissive, roles, qual, with_check "
        "FROM pg_policies WHERE schemaname='public'"
    )).fetchall()
    # group policies by table
    by_table: dict[str, list] = {}
    for r in policy_rows:
        by_table.setdefault(r[1], []).append(r)

    # 1. Widen institutions.id
    # Drop policies on institutions first
    for r in by_table.get("institutions", []):
        bind.execute(sa.text(f'DROP POLICY IF EXISTS "{r[2]}" ON public.institutions'))
    bind.execute(sa.text(
        "ALTER TABLE public.institutions ALTER COLUMN id TYPE character varying(32)"
    ))
    bind.execute(sa.text(
        "ALTER TABLE public.institutions ALTER COLUMN code TYPE character varying(32)"
    ))
    # Recreate policies on institutions
    for r in by_table.get("institutions", []):
        roles = r[5] if r[5] else ["PUBLIC"]
        role_str = ", ".join(roles)
        qual = r[6] or "true"
        wcheck = r[7]
        permissive = "PERMISSIVE" if r[4] else "RESTRICTIVE"
        cmd = r[3]
        sql = f'CREATE POLICY "{r[2]}" ON public.institutions AS {permissive} FOR {cmd} TO {role_str}'
        if qual and qual != "true":
            sql += f" USING ({qual})"
        if wcheck:
            sql += f" WITH CHECK ({wcheck})"
        bind.execute(sa.text(sql))

    # 2. Widen every institution_id column (dropping/recreating policies as needed)
    rows = bind.execute(sa.text(
        "SELECT table_name FROM information_schema.columns "
        "WHERE table_schema='public' AND column_name='institution_id' "
        "AND data_type='character varying' AND character_maximum_length < 32"
    )).fetchall()
    for (tname,) in rows:
        # drop policies on this table
        for r in by_table.get(tname, []):
            bind.execute(sa.text(f'DROP POLICY IF EXISTS "{r[2]}" ON public."{tname}"'))
        bind.execute(sa.text(
            f'ALTER TABLE public."{tname}" ALTER COLUMN institution_id TYPE character varying(32)'
        ))
        # recreate policies
        for r in by_table.get(tname, []):
            roles = r[5] if r[5] else ["PUBLIC"]
            role_str = ", ".join(roles)
            qual = r[6] or "true"
            wcheck = r[7]
            permissive = "PERMISSIVE" if r[4] else "RESTRICTIVE"
            cmd = r[3]
            sql = f'CREATE POLICY "{r[2]}" ON public."{tname}" AS {permissive} FOR {cmd} TO {role_str}'
            if qual and qual != "true":
                sql += f" USING ({qual})"
            if wcheck:
                sql += f" WITH CHECK ({wcheck})"
            bind.execute(sa.text(sql))

    # 3. Ensure platform_support_sessions exists (idempotent).
    bind.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.platform_support_sessions (
            id character varying(40) PRIMARY KEY,
            institution_id character varying(32) NOT NULL REFERENCES public.institutions(id) ON DELETE CASCADE,
            requested_by character varying(128) NOT NULL,
            requested_by_email character varying(255),
            reason character varying(200) NOT NULL,
            status character varying(20) NOT NULL DEFAULT 'PENDING',
            approved_by character varying(128),
            scope jsonb NOT NULL DEFAULT '{}'::jsonb,
            expires_at timestamp with time zone,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            updated_at timestamp with time zone NOT NULL DEFAULT now(),
            closed_at timestamp with time zone
        )
    """))
    bind.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_platform_support_sessions_institution "
        "ON public.platform_support_sessions (institution_id)"
    ))
    bind.execute(sa.text("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.platform_support_sessions TO intelliattend_app;
            END IF;
        END
        $$;
    """))

    # 4. Backfill admission_clerk permissions for existing tenants.
    bind.execute(sa.text("""
        INSERT INTO public.institution_role_permissions (institution_id, role_key, permission, allowed, updated_at)
        SELECT ir.institution_id, 'admission_clerk', p.perm, TRUE, now()
        FROM public.institution_roles ir
        CROSS JOIN (VALUES ('admission:enrol'), ('admission:fee')) AS p(perm)
        WHERE ir.role_key = 'admission_clerk'
        ON CONFLICT (institution_id, role_key, permission) DO NOTHING
    """))


def downgrade() -> None:
    pass