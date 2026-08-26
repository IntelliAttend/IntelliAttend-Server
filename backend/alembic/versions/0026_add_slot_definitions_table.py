"""Add slot_definitions table and slot_definition_id FK to timetable_slots.

Creates the institution-wide time grid table that explicitly defines
periods and breaks. Each row represents one slot in the daily schedule.

This migration is idempotent — safe to re-run if partially applied.

Revision ID: 0026
Revises: 7471fda23c00
Create Date: 2026-08-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0026"
down_revision: Union[str, Sequence[str], None] = "7471fda23c00"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Use raw SQL for IF NOT EXISTS guards — makes migration idempotent.
    # Alembic's op.create_table() doesn't support IF NOT EXISTS natively.

    conn = op.get_bind()

    # 1. Create slot_definitions table (idempotent)
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS slot_definitions (
            id SERIAL PRIMARY KEY,
            institution_id VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
            period_number INTEGER NOT NULL,
            period_name VARCHAR(100) NOT NULL,
            start_time TIME NOT NULL,
            end_time TIME NOT NULL,
            is_break BOOLEAN NOT NULL DEFAULT FALSE,
            slot_type VARCHAR(30) NOT NULL DEFAULT 'regular',
            sort_order INTEGER NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_slot_definitions_inst_period UNIQUE (institution_id, period_number),
            CONSTRAINT uq_slot_definitions_inst_time UNIQUE (institution_id, start_time, end_time),
            CONSTRAINT ck_slot_definitions_slot_type CHECK (slot_type IN ('regular', 'break', 'lab')),
            CONSTRAINT ck_slot_definitions_time_order CHECK (start_time < end_time)
        )
    """))

    # 2. Create index (idempotent)
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_slot_definitions_inst_sort
        ON slot_definitions (institution_id, sort_order)
    """))

    # 3. Add slot_definition_id column to timetable_slots (idempotent)
    # Check if column exists first
    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'timetable_slots' AND column_name = 'slot_definition_id'
    """))
    if result.fetchone() is None:
        conn.execute(sa.text("""
            ALTER TABLE timetable_slots
            ADD COLUMN slot_definition_id INTEGER
            REFERENCES slot_definitions(id) ON DELETE SET NULL
        """))

    # 4. Create index on timetable_slots.slot_definition_id (idempotent)
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_timetable_slots_slot_definition
        ON timetable_slots (slot_definition_id)
    """))

    # 5. Create FK constraint if it doesn't exist
    result = conn.execute(sa.text("""
        SELECT constraint_name FROM information_schema.table_constraints
        WHERE table_name = 'timetable_slots'
        AND constraint_name = 'fk_timetable_slots_slot_definition'
    """))
    if result.fetchone() is None:
        conn.execute(sa.text("""
            ALTER TABLE timetable_slots
            ADD CONSTRAINT fk_timetable_slots_slot_definition
            FOREIGN KEY (slot_definition_id) REFERENCES slot_definitions(id) ON DELETE SET NULL
        """))


def downgrade() -> None:
    conn = op.get_bind()

    # Drop FK constraint if exists
    conn.execute(sa.text("""
        ALTER TABLE timetable_slots
        DROP CONSTRAINT IF EXISTS fk_timetable_slots_slot_definition
    """))

    # Drop index if exists
    conn.execute(sa.text("""
        DROP INDEX IF EXISTS ix_timetable_slots_slot_definition
    """))

    # Drop column if exists
    result = conn.execute(sa.text("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'timetable_slots' AND column_name = 'slot_definition_id'
    """))
    if result.fetchone() is not None:
        conn.execute(sa.text("""
            ALTER TABLE timetable_slots DROP COLUMN slot_definition_id
        """))

    # Drop index if exists
    conn.execute(sa.text("""
        DROP INDEX IF EXISTS ix_slot_definitions_inst_sort
    """))

    # Drop table if exists
    conn.execute(sa.text("DROP TABLE IF EXISTS slot_definitions"))
