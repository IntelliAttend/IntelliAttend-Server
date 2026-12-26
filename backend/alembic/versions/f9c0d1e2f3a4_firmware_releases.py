"""Firmware releases control table.

Revision ID: f9c0d1e2f3a4
Revises: f8b9c0d1e2f3
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "f9c0d1e2f3a4"
down_revision = "f8b9c0d1e2f3"
branch_labels = None
depends_on = None

_UP = """
CREATE TABLE IF NOT EXISTS public.firmware_releases (
    id character varying(36) NOT NULL,
    version character varying(32) NOT NULL,
    flutter_version character varying(32) DEFAULT ''::character varying NOT NULL,
    filename character varying(255) NOT NULL,
    sha256 character varying(64) NOT NULL,
    release_notes text DEFAULT ''::text NOT NULL,
    force boolean DEFAULT true NOT NULL,
    rollout_percentage integer DEFAULT 0 NOT NULL,
    status character varying(20) DEFAULT 'staged'::character varying NOT NULL,
    created_by character varying(128) DEFAULT ''::character varying NOT NULL,
    activated_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT firmware_releases_pkey PRIMARY KEY (id),
    CONSTRAINT firmware_releases_version_key UNIQUE (version),
    CONSTRAINT ck_firmware_releases_status CHECK (
        (status)::text = ANY (ARRAY[
            'staged'::character varying, 'active'::character varying,
            'superseded'::character varying, 'rolled_back'::character varying]::text[])
    ),
    CONSTRAINT ck_firmware_releases_rollout CHECK (
        rollout_percentage >= 0 AND rollout_percentage <= 100
    )
);

CREATE INDEX IF NOT EXISTS ix_firmware_releases_status_created
    ON public.firmware_releases USING btree (status, created_at DESC);

ALTER TABLE ONLY public.firmware_releases ENABLE ROW LEVEL SECURITY;
ALTER TABLE ONLY public.firmware_releases FORCE ROW LEVEL SECURITY;

DO $policy$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.firmware_releases'::regclass AND polname = 'platform_only'
    ) THEN
        CREATE POLICY platform_only ON public.firmware_releases FOR ALL USING (
            current_setting('app.current_platform', true) = 'true'
        );
    END IF;
END
$policy$;

DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.firmware_releases TO intelliattend_app;
    END IF;
END
$grant$;
"""


def upgrade() -> None:
    op.execute(sa.text(_UP))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS public.firmware_releases;"))
