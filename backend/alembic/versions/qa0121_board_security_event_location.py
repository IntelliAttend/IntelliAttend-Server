"""Add source/location columns to board_security_events for USB media scans."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "qa0121_board_security_event_location"
down_revision = "qa0120_board_security_posture"
branch_labels = None
depends_on = None

_UP = """
ALTER TABLE public.board_security_events
    ADD COLUMN IF NOT EXISTS source character varying(16) DEFAULT 'host'::character varying NOT NULL;
ALTER TABLE public.board_security_events
    ADD COLUMN IF NOT EXISTS location text;
ALTER TABLE public.board_security_events
    ADD COLUMN IF NOT EXISTS usb_drive_label character varying(128);

CREATE INDEX IF NOT EXISTS ix_board_security_events_institution_source
    ON public.board_security_events USING btree (institution_id, source, detected_at DESC);
"""


def upgrade() -> None:
    op.execute(sa.text(_UP))


def downgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TABLE public.board_security_events "
            "DROP COLUMN IF EXISTS source, "
            "DROP COLUMN IF EXISTS location, "
            "DROP COLUMN IF EXISTS usb_drive_label;"
        )
    )
