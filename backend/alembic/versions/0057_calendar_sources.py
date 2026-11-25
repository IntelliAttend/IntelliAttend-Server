"""Calendar sources — coloured, toggleable calendars (Apple/Google model).

Revision ID: 0057_calendar_sources
Revises: 0056_calendar_day_tasks

Adds tenant-scoped sources so items can be filtered by visibility without
deletion. Seeds the standard sources for every existing institution.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0057_calendar_sources"
down_revision: Union[str, None] = "0056_calendar_day_tasks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "calendar_sources"


def upgrade() -> None:
    if TABLE not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            TABLE,
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("code", sa.String(30), nullable=False),
            sa.Column("label", sa.String(80), nullable=False),
            sa.Column("color", sa.String(20), nullable=False),
            sa.Column("module", sa.String(30), nullable=False),
            sa.Column("authority_roles", sa.JSON(), nullable=False),
            sa.Column("visible_by_default", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
            ),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
            sa.CheckConstraint("color LIKE '#%'", name="ck_calendar_sources_color"),
        )
    existing = {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(TABLE)}
    if "uq_calendar_sources_tenant_code" not in existing:
        op.create_index(
            "uq_calendar_sources_tenant_code", TABLE, ["institution_id", "code"], unique=True
        )

    op.execute(
        """
        INSERT INTO calendar_sources (
            id, institution_id, code, label, color, module, authority_roles,
            visible_by_default, is_active, created_at, updated_at
        )
        SELECT i.id || ':' || v.code, i.id, v.code, v.label, v.color, v.module,
               CAST(v.roles AS jsonb), true, true, now(), now()
        FROM institutions i
        CROSS JOIN (VALUES
            ('holiday', 'Holidays', '#ef4444', 'attendance_core', '["admin","principal"]'),
            ('working', 'Special working days', '#0d9488', 'attendance_core', '["admin","principal"]'),
            ('exam', 'Examinations', '#6366f1', 'examinations', '["admin","principal","exam_cell"]'),
            ('academic_plan', 'Academic plans', '#f59e0b', 'admin_console', '["admin","principal","hod"]'),
            ('event', 'Events', '#ec4899', 'admin_console', '["admin","principal"]'),
            ('day_tasks', 'Day tasks', '#0ea5e9', 'admin_console', '["admin"]')
        ) AS v(code, label, color, module, roles)
        WHERE NOT EXISTS (
            SELECT 1 FROM calendar_sources s
            WHERE s.institution_id = i.id AND s.code = v.code
        )
        """
    )


def downgrade() -> None:
    if "uq_calendar_sources_tenant_code" in {
        idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(TABLE)
    }:
        op.drop_index("uq_calendar_sources_tenant_code", table_name=TABLE)
    if TABLE in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table(TABLE)
