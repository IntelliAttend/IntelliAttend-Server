"""Board host-security posture and event ingestion (contract v1).

Adds tenant-isolated `board_security_events` and defensive posture columns on
`board_profiles`. Idempotent DDL with FORCE RLS + tenant_isolation policy,
matching the board_commands migration pattern.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "qa0120_board_security_posture"
down_revision = "qa0119_org_shared_services"
branch_labels = None
depends_on = None

_UP = """
CREATE TABLE IF NOT EXISTS public.board_security_events (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    board_profile_id bigint NOT NULL,
    board_id character varying(128) NOT NULL,
    event_id character varying(64) NOT NULL,
    event_type character varying(48) NOT NULL,
    risk_level character varying(16) NOT NULL,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    detected_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone NOT NULL,
    resolved_at timestamp with time zone,
    resolved_by character varying(128),
    CONSTRAINT board_security_events_pkey PRIMARY KEY (id),
    CONSTRAINT board_security_events_institution_id_fkey FOREIGN KEY (institution_id)
        REFERENCES public.institutions (id) ON DELETE CASCADE,
    CONSTRAINT board_security_events_board_profile_id_fkey FOREIGN KEY (board_profile_id)
        REFERENCES public.board_profiles (id) ON DELETE CASCADE,
    CONSTRAINT uq_board_security_events_tenant_event UNIQUE (institution_id, event_id)
);

CREATE INDEX IF NOT EXISTS ix_board_security_events_board_detected
    ON public.board_security_events USING btree (board_id, detected_at DESC);
CREATE INDEX IF NOT EXISTS ix_board_security_events_institution_risk
    ON public.board_security_events USING btree (institution_id, risk_level, detected_at DESC);

ALTER TABLE ONLY public.board_security_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE ONLY public.board_security_events FORCE ROW LEVEL SECURITY;

DO $policy$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.board_security_events'::regclass
          AND polname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON public.board_security_events FOR ALL USING (
            (current_setting('app.current_platform', true) = 'true')
            OR (institution_id::text = current_setting('app.current_institution_id', true))
        );
    END IF;
END
$policy$;

DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.board_security_events
            TO intelliattend_app;
    END IF;
END
$grant$;

ALTER TABLE public.board_profiles ADD COLUMN IF NOT EXISTS security_posture jsonb;
ALTER TABLE public.board_profiles ADD COLUMN IF NOT EXISTS security_risk_level character varying(16);
ALTER TABLE public.board_profiles ADD COLUMN IF NOT EXISTS av_product character varying(128);
ALTER TABLE public.board_profiles ADD COLUMN IF NOT EXISTS av_enabled boolean;
ALTER TABLE public.board_profiles ADD COLUMN IF NOT EXISTS av_up_to_date boolean;
ALTER TABLE public.board_profiles ADD COLUMN IF NOT EXISTS secure_boot boolean;
ALTER TABLE public.board_profiles ADD COLUMN IF NOT EXISTS firewall_enabled boolean;
ALTER TABLE public.board_profiles ADD COLUMN IF NOT EXISTS security_checked_at timestamp with time zone;
"""


def upgrade() -> None:
    op.execute(sa.text(_UP))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS public.board_security_events;"))
