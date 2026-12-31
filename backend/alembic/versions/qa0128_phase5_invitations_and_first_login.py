"""Phase 5: staff_invitations + forced first-login password change backfill."""

from __future__ import annotations

from sqlalchemy import text

from alembic import op

revision = "qa0128_phase5_invitations_and_first_login"
down_revision = "qa0127_phase3_flip_use_static_floor"
branch_labels = None
depends_on = None


_UP_TABLE = r"""
CREATE TABLE IF NOT EXISTS public.staff_invitations (
    id character varying(64) NOT NULL,
    institution_id character varying(20) NOT NULL,
    email character varying(255) NOT NULL,
    name character varying(150),
    role_key character varying(40) NOT NULL,
    scope_type character varying(20),
    scope_id character varying(64),
    campus_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    token_hash character varying(128) NOT NULL,
    invited_by_user_id character varying(128) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    accepted_at timestamp with time zone,
    accepted_by_user_id character varying(128),
    revoked_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT staff_invitations_pkey PRIMARY KEY (id),
    CONSTRAINT staff_invitations_token_hash_key UNIQUE (token_hash),
    CONSTRAINT staff_invitations_institution_id_fkey FOREIGN KEY (institution_id)
        REFERENCES public.institutions (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_staff_invitations_institution_email
    ON public.staff_invitations USING btree (institution_id, email);
CREATE INDEX IF NOT EXISTS ix_staff_invitations_institution_created
    ON public.staff_invitations USING btree (institution_id, created_at DESC);

ALTER TABLE ONLY public.staff_invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE ONLY public.staff_invitations FORCE ROW LEVEL SECURITY;

DO $policy$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.staff_invitations'::regclass
          AND polname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON public.staff_invitations FOR ALL USING (
            (current_setting('app.current_platform', true) = 'true')
            OR (institution_id::text = current_setting('app.current_institution_id', true))
        );
    END IF;
END
$policy$;

DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.staff_invitations
            TO intelliattend_app;
    END IF;
END
$grant$;
"""

_HELPER = r"""
CREATE OR REPLACE FUNCTION lookup_staff_invitation_by_token_hash(p_token_hash TEXT)
RETURNS TABLE (
    id character varying(64),
    institution_id character varying(20),
    email character varying(255),
    name character varying(150),
    role_key character varying(40),
    scope_type character varying(20),
    scope_id character varying(64),
    campus_ids jsonb,
    invited_by_user_id character varying(128),
    expires_at timestamp with time zone,
    accepted_at timestamp with time zone,
    accepted_by_user_id character varying(128),
    revoked_at timestamp with time zone,
    created_at timestamp with time zone
) AS $$
    SELECT id, institution_id, email, name, role_key, scope_type, scope_id,
           campus_ids, invited_by_user_id, expires_at, accepted_at,
           accepted_by_user_id, revoked_at, created_at
    FROM public.staff_invitations
    WHERE token_hash = p_token_hash;
$$ LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp;

DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
        GRANT EXECUTE ON FUNCTION lookup_staff_invitation_by_token_hash(TEXT) TO intelliattend_app;
    END IF;
END
$grant$;
"""


def upgrade() -> None:
    # 1. Backfill first_login_completed for existing active users (zero lockout).
    op.execute(text("""
        UPDATE users
        SET first_login_completed = TRUE
        WHERE is_active = TRUE
          AND COALESCE(first_login_completed, FALSE) = FALSE;
    """))

    # 2. Create staff_invitations table + RLS.
    op.execute(text(_UP_TABLE))

    # 3. SECURITY DEFINER lookup helper (pinned search_path).
    op.execute(text(_HELPER))


def downgrade() -> None:
    op.execute(text("DROP FUNCTION IF EXISTS lookup_staff_invitation_by_token_hash(TEXT);"))
    op.execute(text("DROP TABLE IF EXISTS public.staff_invitations;"))
    # Backfill is intentionally not reverted (cannot distinguish prior state).
