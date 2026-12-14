"""Guardian phone OTP: challenges table + admission verified stamp.

- ``phone_otp_challenges`` — salted-hash OTP rows (send/verify/consume).
- ``admissions.guardian_phone_verified_at`` — stamped when a verified
  challenge is consumed by an admission create/update.

Revision ID: l3f7a9c2e8b4
Revises: k5a8d2e7f1b3
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "l3f7a9c2e8b4"
down_revision = "k5a8d2e7f1b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        """
        CREATE TABLE IF NOT EXISTS public.phone_otp_challenges (
            id character varying(40) NOT NULL,
            institution_id character varying(20),
            purpose character varying(30) NOT NULL DEFAULT 'guardian_phone',
            phone character varying(20) NOT NULL,
            code_hash character varying(64) NOT NULL,
            salt character varying(32) NOT NULL,
            attempts integer NOT NULL DEFAULT 0,
            expires_at timestamp with time zone NOT NULL,
            verified_at timestamp with time zone,
            consumed_at timestamp with time zone,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            updated_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT pk_phone_otp_challenges PRIMARY KEY (id),
            CONSTRAINT fk_phone_otp_challenges_institution
                FOREIGN KEY (institution_id) REFERENCES public.institutions(id) ON DELETE CASCADE
        )
        """
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_phone_otp_lookup "
        "ON public.phone_otp_challenges (institution_id, phone, purpose, created_at)"
    ))
    op.execute(sa.text(
        "ALTER TABLE public.admissions "
        "ADD COLUMN IF NOT EXISTS guardian_phone_verified_at timestamp with time zone"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS public.ix_phone_otp_lookup"))
    op.execute(sa.text("DROP TABLE IF EXISTS public.phone_otp_challenges"))
    op.execute(sa.text(
        "ALTER TABLE public.admissions DROP COLUMN IF EXISTS guardian_phone_verified_at"
    ))
