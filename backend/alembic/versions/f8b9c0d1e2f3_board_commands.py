"""Board commands table (persisted device commands).

Revision ID: f8b9c0d1e2f3
Revises: e6f7a8b9c0d1
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "f8b9c0d1e2f3"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None

_UP = """
CREATE TABLE IF NOT EXISTS public.board_commands (
    id character varying(36) NOT NULL,
    institution_id character varying(20) NOT NULL,
    board_profile_id bigint NOT NULL,
    board_id character varying(128) NOT NULL,
    command character varying(32) NOT NULL,
    delay_seconds integer DEFAULT 60 NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    issued_by character varying(128) DEFAULT ''::character varying NOT NULL,
    delivered_at timestamp with time zone,
    ack_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT board_commands_pkey PRIMARY KEY (id),
    CONSTRAINT board_commands_institution_id_fkey FOREIGN KEY (institution_id)
        REFERENCES public.institutions (id) ON DELETE CASCADE,
    CONSTRAINT board_commands_board_profile_id_fkey FOREIGN KEY (board_profile_id)
        REFERENCES public.board_profiles (id) ON DELETE CASCADE,
    CONSTRAINT ck_board_commands_command CHECK (
        (command)::text = ANY (ARRAY[
            'restart'::character varying, 'shutdown'::character varying,
            'cancel_shutdown'::character varying]::text[])
    ),
    CONSTRAINT ck_board_commands_status CHECK (
        (status)::text = ANY (ARRAY[
            'pending'::character varying, 'delivered'::character varying,
            'acknowledged'::character varying, 'failed'::character varying]::text[])
    )
);

CREATE INDEX IF NOT EXISTS ix_board_commands_board_status
    ON public.board_commands USING btree (board_id, status);
CREATE INDEX IF NOT EXISTS ix_board_commands_institution_created
    ON public.board_commands USING btree (institution_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_board_commands_profile_created
    ON public.board_commands USING btree (board_profile_id, created_at DESC);

ALTER TABLE ONLY public.board_commands ENABLE ROW LEVEL SECURITY;
ALTER TABLE ONLY public.board_commands FORCE ROW LEVEL SECURITY;

DO $policy$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.board_commands'::regclass AND polname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON public.board_commands FOR ALL USING (
            (current_setting('app.current_platform', true) = 'true')
            OR (institution_id::text = current_setting('app.current_institution_id', true))
        );
    END IF;
END
$policy$;

DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.board_commands TO intelliattend_app;
    END IF;
END
$grant$;
"""


def upgrade() -> None:
    op.execute(sa.text(_UP))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS public.board_commands;"))
