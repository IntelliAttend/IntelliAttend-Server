"""Ensure artifact tables exist (idempotent).

Databases bootstrapped from the pre-closure snapshot were stamped at head
without ever running 0092, so ``artifacts``/``artifact_usage`` are missing
there even though the code (and the onboarding asset upload) requires them.
This revision creates them if absent — with TIMESTAMPTZ timestamps, indexes,
FORCE RLS, the tenant_isolation policy and guarded grants — and is a no-op
on databases that already have them (fresh bootstrap.sql snapshots do).

Revision ID: e6f7a8b9c0d1
Revises: d5e1f2a3b4c6
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "e6f7a8b9c0d1"
down_revision = "d5e1f2a3b4c6"
branch_labels = None
depends_on = None

_UP = """
CREATE TABLE IF NOT EXISTS public.artifacts (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    owner_id character varying(128) NOT NULL,
    entity_type character varying(48) NOT NULL,
    entity_id character varying(36),
    kind character varying(48) NOT NULL,
    storage_path character varying(1024) NOT NULL,
    sha256 character varying(64) NOT NULL,
    mime character varying(128) NOT NULL,
    size_bytes bigint DEFAULT 0 NOT NULL,
    security_status character varying(32) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    expires_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT artifacts_pkey PRIMARY KEY (id),
    CONSTRAINT artifacts_storage_path_key UNIQUE (storage_path),
    CONSTRAINT artifacts_institution_id_fkey FOREIGN KEY (institution_id)
        REFERENCES public.institutions (id)
);

CREATE TABLE IF NOT EXISTS public.artifact_usage (
    institution_id character varying(20) NOT NULL,
    user_id character varying(128) NOT NULL,
    kind character varying(48) NOT NULL,
    bytes bigint DEFAULT 0 NOT NULL,
    count integer DEFAULT 0 NOT NULL,
    CONSTRAINT artifact_usage_pkey PRIMARY KEY (institution_id, user_id, kind),
    CONSTRAINT artifact_usage_institution_id_fkey FOREIGN KEY (institution_id)
        REFERENCES public.institutions (id)
);

CREATE INDEX IF NOT EXISTS ix_artifacts_entity
    ON public.artifacts USING btree (institution_id, entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_artifacts_kind
    ON public.artifacts USING btree (institution_id, kind);
CREATE INDEX IF NOT EXISTS ix_artifacts_sha256
    ON public.artifacts USING btree (sha256);
CREATE INDEX IF NOT EXISTS ix_artifacts_institution_id
    ON public.artifacts USING btree (institution_id);
CREATE INDEX IF NOT EXISTS ix_artifacts_owner_id
    ON public.artifacts USING btree (owner_id);

ALTER TABLE ONLY public.artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE ONLY public.artifacts FORCE ROW LEVEL SECURITY;
ALTER TABLE ONLY public.artifact_usage ENABLE ROW LEVEL SECURITY;
ALTER TABLE ONLY public.artifact_usage FORCE ROW LEVEL SECURITY;

DO $policy$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.artifacts'::regclass AND polname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON public.artifacts FOR ALL USING (
            (current_setting('app.current_platform', true) = 'true')
            OR (institution_id::text = current_setting('app.current_institution_id', true))
        );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.artifact_usage'::regclass AND polname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON public.artifact_usage FOR ALL USING (
            (current_setting('app.current_platform', true) = 'true')
            OR (institution_id::text = current_setting('app.current_institution_id', true))
        );
    END IF;
END
$policy$;

DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.artifacts TO intelliattend_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.artifact_usage TO intelliattend_app;
    END IF;
END
$grant$;
"""


def upgrade() -> None:
    op.execute(sa.text(_UP))


def downgrade() -> None:
    # Additive ensure-migration: dropping these tables on downgrade would
    # destroy artifact history on databases where 0092 created them. The
    # correct reverse is a no-op; fresh databases rebuild from bootstrap.sql.
    pass
