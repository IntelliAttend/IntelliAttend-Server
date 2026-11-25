"""Canonical calendar declarations — holidays, exams, plans and events.

Revision ID: 0055_calendar_declarations
Revises: 0054_calendar_authority_fields

Creates one canonical, tenant-scoped declaration table for every category on
the academic timeline. Existing ``calendar_days`` rows are backfilled as the
matching category so no historical decision is lost; that table becomes a
legacy read table and is no longer written by the application.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0055_calendar_declarations"
down_revision: Union[str, None] = "0054_calendar_authority_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "calendar_declarations"
INDEXES = {
    "ix_calendar_declarations_lookup": ["institution_id", "starts_on", "ends_on"],
    "ix_calendar_declarations_scope": ["institution_id", "scope_type", "scope_id"],
    "ix_calendar_declarations_category": ["institution_id", "category_code"],
}


def upgrade() -> None:
    if TABLE not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            TABLE,
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("category_code", sa.String(30), nullable=False),
            sa.Column("name", sa.String(100), nullable=False),
            sa.Column("starts_on", sa.Date(), nullable=False),
            sa.Column("ends_on", sa.Date(), nullable=True),
            sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"),
            sa.Column("scope_id", sa.String(50), nullable=True),
            sa.Column("is_half_day", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("half_day_part", sa.String(10), nullable=True),
            sa.Column("half_day_boundary_time", sa.Time(), nullable=True),
            sa.Column("follows_day", sa.SmallInteger(), nullable=True),
            sa.Column("reason_code", sa.String(30), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="published"),
            sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
            sa.Column(
                "source_module", sa.String(30), nullable=False, server_default="attendance_core"
            ),
            sa.Column("authority_id", sa.String(128), nullable=True),
            sa.Column("declared_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["authority_id"], ["users.id"], ondelete="SET NULL"),
            sa.CheckConstraint(
                "category_code IN ('holiday', 'working', 'exam', 'academic_plan', 'event')",
                name="ck_calendar_declarations_category",
            ),
            sa.CheckConstraint(
                "status IN ('draft', 'published', 'superseded')",
                name="ck_calendar_declarations_status",
            ),
            sa.CheckConstraint(
                "scope_type IN ('institution', 'campus', 'department', 'program', 'section')",
                name="ck_calendar_declarations_scope_type",
            ),
            sa.CheckConstraint(
                "ends_on IS NULL OR ends_on >= starts_on", name="ck_calendar_declarations_bounds"
            ),
            sa.CheckConstraint(
                "follows_day IS NULL OR follows_day BETWEEN 1 AND 7",
                name="ck_calendar_declarations_follows_day",
            ),
            sa.CheckConstraint(
                "NOT is_half_day OR (half_day_part IS NOT NULL"
                " AND half_day_boundary_time IS NOT NULL)",
                name="ck_calendar_declarations_half_day",
            ),
        )

    existing_indexes = {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(TABLE)}
    for name, columns in INDEXES.items():
        if name not in existing_indexes:
            op.create_index(name, TABLE, columns)

    op.execute(
        """
        INSERT INTO calendar_declarations (
            institution_id, category_code, name, starts_on, ends_on,
            scope_type, scope_id, is_half_day, half_day_part, half_day_boundary_time,
            follows_day, reason_code, notes, status, source_module,
            authority_id, declared_at, version_no, created_at, updated_at
        )
        SELECT
            institution_id,
            CASE kind
                WHEN 'working' THEN 'working'
                WHEN 'exam' THEN 'exam'
                WHEN 'event' THEN 'event'
                ELSE 'holiday'
            END,
            COALESCE(NULLIF(trim(name), ''), kind),
            date, ends_on, scope_type, scope_id,
            COALESCE(is_half_day, false), half_day_part, half_day_boundary_time,
            follows_day, reason_code, notes, 'published',
            COALESCE(source, 'authority'),
            declared_by, declared_at, 1, created_at, updated_at
        FROM calendar_days
        WHERE NOT EXISTS (
            SELECT 1 FROM calendar_declarations d
            WHERE d.institution_id = calendar_days.institution_id
              AND d.starts_on = calendar_days.date
              AND d.scope_type = calendar_days.scope_type
              AND d.scope_id IS NOT DISTINCT FROM calendar_days.scope_id
        )
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    for name in INDEXES:
        if name in {idx["name"] for idx in sa.inspect(bind).get_indexes(TABLE)}:
            op.drop_index(name, table_name=TABLE)
    if TABLE in sa.inspect(bind).get_table_names():
        op.drop_table(TABLE)
