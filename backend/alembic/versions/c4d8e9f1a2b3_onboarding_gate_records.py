"""Append-only onboarding gate records and one-time handover records.

One revision, two tables, all database-level guardrails in place:

* ``tenant_onboarding_records`` is the legally defensible, versioned snapshot
  of the five gates. Rows are immutable; later changes append a new version.
* ``tenant_handovers`` is one-time per institution and never stores a secret.

Both tables are tenant-scoped with FORCE RLS. Tenants may read their own rows;
only a platform identity may insert. UPDATE/DELETE are refused by trigger and
by privilege, so immutability does not depend on application code.

Revision ID: c4d8e9f1a2b3
Revises: b7e3f1a94c20
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "c4d8e9f1a2b3"
down_revision = "b7e3f1a94c20"
branch_labels = None
depends_on = None

_JSON = JSONB().with_variant(sa.JSON, "sqlite")
_RUNTIME_ROLE = "intelliattend_app"

_TABLES = ("tenant_onboarding_records", "tenant_handovers")
_TRIGGERS = {
    "tenant_onboarding_records": "trg_tenant_onboarding_record_immutable",
    "tenant_handovers": "trg_tenant_handover_immutable",
}

_IMMUTABILITY_FN = """
CREATE OR REPLACE FUNCTION prevent_onboarding_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'ONBOARDING_ROW_IMMUTABLE'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;
"""

_POLICIES = """
DO $policy$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.tenant_onboarding_records'::regclass
          AND polname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON public.tenant_onboarding_records
            FOR SELECT USING (
                (current_setting('app.current_platform', true) = 'true')
                OR (institution_id::text = current_setting('app.current_institution_id', true))
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.tenant_onboarding_records'::regclass
          AND polname = 'platform_admin_insert'
    ) THEN
        CREATE POLICY platform_admin_insert ON public.tenant_onboarding_records
            FOR INSERT WITH CHECK (current_setting('app.current_platform', true) = 'true');
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.tenant_handovers'::regclass
          AND polname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON public.tenant_handovers
            FOR SELECT USING (
                (current_setting('app.current_platform', true) = 'true')
                OR (institution_id::text = current_setting('app.current_institution_id', true))
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.tenant_handovers'::regclass
          AND polname = 'platform_admin_insert'
    ) THEN
        CREATE POLICY platform_admin_insert ON public.tenant_handovers
            FOR INSERT WITH CHECK (current_setting('app.current_platform', true) = 'true');
    END IF;
END
$policy$;
"""

_GRANTS = """
DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
        GRANT SELECT, INSERT ON TABLE public.tenant_onboarding_records TO intelliattend_app;
        GRANT SELECT, INSERT ON TABLE public.tenant_handovers TO intelliattend_app;
        REVOKE UPDATE, DELETE ON TABLE public.tenant_onboarding_records FROM intelliattend_app;
        REVOKE UPDATE, DELETE ON TABLE public.tenant_handovers FROM intelliattend_app;
    END IF;
END
$grant$;
"""


def upgrade() -> None:
    op.create_table(
        "tenant_onboarding_records",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "institution_id", sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("version", sa.Integer, nullable=False, server_default=sa.text("1")),
        sa.Column(
            "supersedes_id", sa.String(40),
            sa.ForeignKey("tenant_onboarding_records.id", ondelete="RESTRICT"), nullable=True,
        ),
        sa.Column("payload_json", _JSON, nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("attestation_json", _JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("version >= 1", name="ck_tenant_onboarding_record_version"),
        sa.CheckConstraint("length(payload_sha256) = 64", name="ck_tenant_onboarding_record_sha256"),
        sa.UniqueConstraint(
            "institution_id", "version",
            name="uq_tenant_onboarding_record_institution_version",
        ),
    )
    op.create_index(
        "ix_tenant_onboarding_record_institution", "tenant_onboarding_records", ["institution_id"]
    )
    op.create_index(
        "ix_tenant_onboarding_record_supersedes", "tenant_onboarding_records", ["supersedes_id"]
    )

    op.create_table(
        "tenant_handovers",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "institution_id", sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("operator_user_id", sa.String(128), nullable=False),
        sa.Column("firebase_uid", sa.String(128), nullable=False),
        sa.Column("operator_email", sa.String(255), nullable=False),
        sa.Column(
            "onboarding_record_id", sa.String(40),
            sa.ForeignKey("tenant_onboarding_records.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("payload_sha256_ref", sa.String(64), nullable=False),
        sa.Column("handed_over_by", sa.String(128), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("length(payload_sha256_ref) = 64", name="ck_tenant_handover_sha256"),
        sa.UniqueConstraint("institution_id", name="uq_tenant_handover_institution"),
    )
    op.create_index(
        "ix_tenant_handover_onboarding_record", "tenant_handovers", ["onboarding_record_id"]
    )

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in _TABLES:
        bind.execute(sa.text(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY"))

    bind.execute(sa.text(_POLICIES))
    bind.execute(sa.text(_IMMUTABILITY_FN))
    for table, trigger in _TRIGGERS.items():
        bind.execute(
            sa.text(
                f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON public.{table} "
                f"FOR EACH ROW EXECUTE FUNCTION prevent_onboarding_mutation()"
            )
        )
    bind.execute(sa.text(_GRANTS))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table, trigger in _TRIGGERS.items():
            bind.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger} ON public.{table}"))
        for table in _TABLES:
            bind.execute(sa.text(f"DROP POLICY IF EXISTS tenant_isolation ON public.{table}"))
            bind.execute(sa.text(f"DROP POLICY IF EXISTS platform_admin_insert ON public.{table}"))
        bind.execute(sa.text("DROP FUNCTION IF EXISTS prevent_onboarding_mutation()"))

    # Reverse FK order: handovers reference onboarding records.
    op.drop_table("tenant_handovers")
    op.drop_table("tenant_onboarding_records")
