"""Ensure versioned timetable entries tables exist.

Earlier local chains created `timetable_versions` without the entries tables,
so draft validation/publish failed with UndefinedTable. This migration is
idempotent and safe on both chains.

Revision ID: r8f9g0a1b2c3
Revises: q7e8f9a0b1c2
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "r8f9g0a1b2c3"
down_revision = "q7e8f9a0b1c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        """
        CREATE TABLE IF NOT EXISTS public.timetable_entries (
            id bigserial PRIMARY KEY,
            version_id character varying(64) NOT NULL
                REFERENCES public.timetable_versions(id) ON DELETE CASCADE,
            day_of_week integer NOT NULL,
            period_id integer,
            period_number integer,
            entry_kind character varying(20) NOT NULL DEFAULT 'class',
            course_code character varying(20),
            exam_series_id integer,
            faculty_id character varying(128),
            room_id character varying(50),
            slot_type character varying(30) NOT NULL DEFAULT 'regular',
            is_lab boolean NOT NULL DEFAULT false,
            notes text,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            updated_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT ck_timetable_entries_day CHECK (day_of_week BETWEEN 1 AND 7),
            CONSTRAINT ck_timetable_entries_slot_type CHECK (slot_type IN ('regular', 'lab', 'break')),
            CONSTRAINT ck_timetable_entries_entry_kind CHECK (entry_kind IN ('class', 'exam', 'event', 'duty')),
            CONSTRAINT ck_timetable_entries_payload CHECK (course_code IS NOT NULL OR exam_series_id IS NOT NULL)
        )
        """
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_timetable_entries_version "
        "ON public.timetable_entries (version_id)"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_timetable_entries_version_day "
        "ON public.timetable_entries (version_id, day_of_week)"
    ))
    op.execute(sa.text(
        """
        CREATE TABLE IF NOT EXISTS public.timetable_entry_overrides (
            id bigserial PRIMARY KEY,
            entry_id bigint NOT NULL
                REFERENCES public.timetable_entries(id) ON DELETE CASCADE,
            date date NOT NULL,
            faculty_id character varying(128),
            room_id character varying(50),
            reason text,
            created_by character varying(128),
            created_at timestamp with time zone NOT NULL DEFAULT now()
        )
        """
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS public.timetable_entry_overrides"))
    op.execute(sa.text("DROP TABLE IF EXISTS public.timetable_entries"))
