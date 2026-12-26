"""ATTENDANCE-010: DB-level timetable slot integrity.

Revision ID: w1b2c3d4e5f6
Revises: v1b2c3d4e5f6
"""

from __future__ import annotations

from alembic import op

revision = "w1b2c3d4e5f6"
down_revision = "v1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Some deployments already ship an equivalent check/unique under a
    # different name; don't fail on those.
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conrelid = 'public.timetable_slots'::regclass
              AND contype = 'c'
              AND pg_get_constraintdef(oid) ILIKE '%start_time < end_time%'
          ) THEN
            ALTER TABLE timetable_slots ADD CONSTRAINT ck_timetable_end_after_start
              CHECK (end_time > start_time);
          END IF;
          IF NOT EXISTS (
            SELECT 1 FROM pg_constraint con
            WHERE con.conrelid = 'public.timetable_slots'::regclass
              AND con.contype = 'u'
              AND (
                SELECT array_agg(att.attname ORDER BY x.n)
                FROM unnest(con.conkey) WITH ORDINALITY AS x(attnum, n)
                JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = x.attnum
              ) = ARRAY['institution_id','section_id','day_of_week','start_time']::name[]
          ) THEN
            -- Prod lineage carries exact duplicate slot keys with
            -- faculty_period_alerts FKs attached: repoint to the earliest
            -- ctid survivor before enforcing uniqueness.
            CREATE TEMP TABLE _slot_dedupe AS
            WITH ranked AS (
              SELECT id,
                     FIRST_VALUE(id) OVER (
                       PARTITION BY institution_id, section_id, day_of_week, start_time
                       ORDER BY ctid
                     ) AS keep_id
              FROM public.timetable_slots
            )
            SELECT id AS drop_id, keep_id FROM ranked WHERE id <> keep_id;
            UPDATE public.faculty_period_alerts f
               SET timetable_slot_id = d.keep_id
              FROM _slot_dedupe d
             WHERE f.timetable_slot_id = d.drop_id;
            DELETE FROM public.timetable_slots s
             USING _slot_dedupe d
             WHERE s.id = d.drop_id;
            DROP TABLE _slot_dedupe;
            ALTER TABLE timetable_slots ADD CONSTRAINT uq_timetable_section_day_start
              UNIQUE (institution_id, section_id, day_of_week, start_time);
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_timetable_end_after_start", "timetable_slots", type_="check"
    )
    op.drop_constraint(
        "uq_timetable_section_day_start", "timetable_slots", type_="unique"
    )
