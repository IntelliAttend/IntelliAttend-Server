"""Reconcile schema drift: ensure institution-defined columns exist everywhere.

Revision ID: qa0132_reconcile_schema_drift
Revises: qa0130_plane_separation_no_platform_roles_in_tenant
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "qa0132_reconcile_schema_drift"
down_revision = "qa0130_plane_separation_no_platform_roles_in_tenant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # sections
    op.execute(sa.text(
        "ALTER TABLE public.sections ADD COLUMN IF NOT EXISTS class_level character varying(60)"
    ))
    # admissions
    op.execute(sa.text(
        "ALTER TABLE public.admissions "
        "ADD COLUMN IF NOT EXISTS class_level character varying(60), "
        "ADD COLUMN IF NOT EXISTS quota character varying(30), "
        "ADD COLUMN IF NOT EXISTS term_id character varying(40), "
        "ADD COLUMN IF NOT EXISTS onboarding_attestations jsonb NOT NULL DEFAULT '{}'::jsonb"
    ))
    # student_profiles
    op.execute(sa.text(
        "ALTER TABLE public.student_profiles "
        "ADD COLUMN IF NOT EXISTS class_level character varying(60), "
        "ADD COLUMN IF NOT EXISTS photo_url character varying(512), "
        "ADD COLUMN IF NOT EXISTS village character varying(120), "
        "ADD COLUMN IF NOT EXISTS category character varying(60)"
    ))
    # fee_structures
    op.execute(sa.text(
        "ALTER TABLE public.fee_structures ADD COLUMN IF NOT EXISTS service character varying(20)"
    ))
    # institution_clients
    op.execute(sa.text(
        "ALTER TABLE public.institution_clients "
        "ADD COLUMN IF NOT EXISTS secret_hash character varying(64), "
        "ADD COLUMN IF NOT EXISTS scopes json NOT NULL DEFAULT '[]'::json, "
        "ADD COLUMN IF NOT EXISTS status character varying(20) NOT NULL DEFAULT 'ACTIVE', "
        "ADD COLUMN IF NOT EXISTS rotated_at timestamp with time zone, "
        "ADD COLUMN IF NOT EXISTS revoked_at timestamp with time zone"
    ))

    # indexes (idempotent)
    for table in ("admissions", "student_profiles"):
        op.execute(sa.text(
            f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_class_level "
            f"ON public.{table} (institution_id, class_level)"
        ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_admissions_quota ON public.admissions (institution_id, quota)"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_admissions_term ON public.admissions (institution_id, term_id)"
    ))


def downgrade() -> None:
    # Non-destructive downgrade: drop only the columns added here.
    for table in ("admissions", "student_profiles"):
        op.execute(sa.text(f"DROP INDEX IF EXISTS public.ix_{table}_institution_class_level"))
    op.execute(sa.text("DROP INDEX IF EXISTS public.ix_admissions_quota"))
    op.execute(sa.text("DROP INDEX IF EXISTS public.ix_admissions_term"))
    op.execute(sa.text("ALTER TABLE public.admissions DROP COLUMN IF EXISTS onboarding_attestations"))
    op.execute(sa.text("ALTER TABLE public.admissions DROP COLUMN IF EXISTS term_id"))
    op.execute(sa.text("ALTER TABLE public.admissions DROP COLUMN IF EXISTS quota"))
    op.execute(sa.text("ALTER TABLE public.admissions DROP COLUMN IF EXISTS class_level"))
    op.execute(sa.text("ALTER TABLE public.student_profiles DROP COLUMN IF EXISTS category"))
    op.execute(sa.text("ALTER TABLE public.student_profiles DROP COLUMN IF EXISTS village"))
    op.execute(sa.text("ALTER TABLE public.student_profiles DROP COLUMN IF EXISTS photo_url"))
    op.execute(sa.text("ALTER TABLE public.student_profiles DROP COLUMN IF EXISTS class_level"))
    op.execute(sa.text("ALTER TABLE public.sections DROP COLUMN IF EXISTS class_level"))
    op.execute(sa.text("ALTER TABLE public.fee_structures DROP COLUMN IF EXISTS service"))
    op.execute(sa.text("ALTER TABLE public.institution_clients DROP COLUMN IF EXISTS revoked_at"))
    op.execute(sa.text("ALTER TABLE public.institution_clients DROP COLUMN IF EXISTS rotated_at"))
    op.execute(sa.text("ALTER TABLE public.institution_clients DROP COLUMN IF EXISTS status"))
    op.execute(sa.text("ALTER TABLE public.institution_clients DROP COLUMN IF EXISTS scopes"))
    op.execute(sa.text("ALTER TABLE public.institution_clients DROP COLUMN IF EXISTS secret_hash"))