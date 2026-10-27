"""Backfill schema objects skipped by stamp-ahead histories.

backup/intelliattend_school.dump (and the production database it mirrors)
is alembic-stamped at ``0029_add_lab_group_id`` — a revision whose chain
already contains 0025/0026/0028 — yet those revisions never executed
against the database. The application code expects their objects
(rooms.capacity, slot_definitions, timetable_slots.slot_definition_id,
media_push_sessions), so this migration re-applies their DDL
idempotently. On databases where the objects already exist (fresh
installations that ran the full chain) it is a no-op.

Revision ID: 0042
Revises: 0041_fix_tz
Create Date: 2026-10-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0042"
down_revision: Union[str, Sequence[str], None] = "0041_fix_tz"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # 0025: rooms.capacity
    conn.execute(
        sa.text(
            "ALTER TABLE rooms "
            "ADD COLUMN IF NOT EXISTS capacity INTEGER NOT NULL DEFAULT 60"
        )
    )

    # 0026: slot_definitions table + index
    conn.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS slot_definitions (
                id SERIAL PRIMARY KEY,
                institution_id VARCHAR(20) NOT NULL
                    REFERENCES institutions(id) ON DELETE CASCADE,
                period_number INTEGER NOT NULL,
                period_name VARCHAR(100) NOT NULL,
                start_time TIME NOT NULL,
                end_time TIME NOT NULL,
                is_break BOOLEAN NOT NULL DEFAULT FALSE,
                slot_type VARCHAR(30) NOT NULL DEFAULT 'regular',
                sort_order INTEGER NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_slot_definitions_inst_period
                    UNIQUE (institution_id, period_number),
                CONSTRAINT uq_slot_definitions_inst_time
                    UNIQUE (institution_id, start_time, end_time),
                CONSTRAINT ck_slot_definitions_slot_type
                    CHECK (slot_type IN ('regular', 'break', 'lab')),
                CONSTRAINT ck_slot_definitions_time_order
                    CHECK (start_time < end_time)
            )
            """
        )
    )
    conn.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_slot_definitions_inst_sort "
            "ON slot_definitions (institution_id, sort_order)"
        )
    )

    # 0026: timetable_slots.slot_definition_id column + FK + index
    conn.execute(
        sa.text(
            "ALTER TABLE timetable_slots "
            "ADD COLUMN IF NOT EXISTS slot_definition_id INTEGER"
        )
    )
    conn.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1
                    FROM pg_constraint
                    WHERE conrelid = 'timetable_slots'::regclass
                      AND confrelid = 'slot_definitions'::regclass
                      AND contype = 'f'
                      AND conkey = ARRAY[(
                          SELECT attnum FROM pg_attribute
                          WHERE attrelid = 'timetable_slots'::regclass
                            AND attname = 'slot_definition_id'
                      )]
                ) THEN
                    ALTER TABLE timetable_slots
                        ADD CONSTRAINT fk_timetable_slots_slot_definition
                        FOREIGN KEY (slot_definition_id)
                        REFERENCES slot_definitions(id) ON DELETE SET NULL;
                END IF;
            END $$
            """
        )
    )
    conn.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_timetable_slots_slot_definition "
            "ON timetable_slots (slot_definition_id)"
        )
    )

    # 0037: row-level security for slot_definitions (0037 silently skipped
    # the table on stamp-ahead databases because it did not exist yet)
    conn.execute(
        sa.text("ALTER TABLE slot_definitions ENABLE ROW LEVEL SECURITY")
    )
    conn.execute(
        sa.text(
            "DROP POLICY IF EXISTS role_scoped_access ON slot_definitions"
        )
    )
    conn.execute(
        sa.text(
            "CREATE POLICY role_scoped_access ON slot_definitions FOR ALL "
            "USING (current_setting('app.current_user_role', true) != '')"
        )
    )

    # 0028: media_push_sessions table + indexes
    conn.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS media_push_sessions (
                id VARCHAR(36) PRIMARY KEY,
                title VARCHAR(255) NOT NULL,
                media_url VARCHAR(2048) NOT NULL,
                media_type VARCHAR(20) NOT NULL,
                display_duration_seconds INTEGER,
                target_config JSON NOT NULL,
                schedule_config JSON,
                status VARCHAR(20) NOT NULL DEFAULT 'active',
                created_by VARCHAR(128) NOT NULL,
                next_fire_at TIMESTAMPTZ,
                last_fired_at TIMESTAMPTZ,
                started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                expires_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    )
    conn.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_media_push_status "
            "ON media_push_sessions (status)"
        )
    )
    conn.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_media_push_next_fire "
            "ON media_push_sessions (next_fire_at)"
        )
    )


def downgrade() -> None:
    # Backfill migration. Deliberately a no-op: downgrading must not drop
    # objects that 0025/0026/0028 own on databases where those ran, and
    # re-running upgrade() is idempotent everywhere else.
    pass
