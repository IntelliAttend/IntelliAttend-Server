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
    # 1. Widen institutions.id (and every institution_id FK column) to varchar(32)
    #    so a 24+ char slug can be used as the tenant id without truncation.
    bind = op.get_bind()
    # institutions.id itself
    bind.execute(sa.text(
        "ALTER TABLE public.institutions ALTER COLUMN id TYPE character varying(32)"
    ))
    bind.execute(sa.text(
        "ALTER TABLE public.institutions ALTER COLUMN code TYPE character varying(32)"
    ))
    # every institution_id column in public schema
    rows = bind.execute(sa.text(
        "SELECT table_name FROM information_schema.columns "
        "WHERE table_schema='public' AND column_name='institution_id' "
        "AND data_type='character varying' AND character_maximum_length < 32"
    )).fetchall()
    for (tname,) in rows:
        bind.execute(sa.text(
            f'ALTER TABLE public."{tname}" ALTER COLUMN institution_id TYPE character varying(32)'
        ))

    # 2. Ensure platform_support_sessions exists (idempotent).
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
    # Guarded grant for the app role.
    bind.execute(sa.text("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.platform_support_sessions TO intelliattend_app;
            END IF;
        END
        $$;
    """))

    # 3. Backfill admission_clerk permissions for existing tenants.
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