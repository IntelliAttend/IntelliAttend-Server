"""Day tasks and events attached to the academic calendar.

Revision ID: 0056_calendar_day_tasks
Revises: 0055_calendar_declarations

Adds tenant-scoped day tasks (task / event / reminder / follow_up) that are
shown in the day-properties panel alongside calendar declarations.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0056_calendar_day_tasks"
down_revision: Union[str, None] = "0055_calendar_declarations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "calendar_day_tasks"
INDEXES = {
    "ix_calendar_day_tasks_date": ["institution_id", "target_date"],
    "ix_calendar_day_tasks_type": ["institution_id", "task_type"],
}


def upgrade() -> None:
    if TABLE not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            TABLE,
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("target_date", sa.Date(), nullable=False),
            sa.Column("title", sa.String(120), nullable=False),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("task_type", sa.String(20), nullable=False, server_default="task"),
            sa.Column("status", sa.String(20), nullable=False, server_default="planned"),
            sa.Column("start_time", sa.Time(), nullable=True),
            sa.Column("end_time", sa.Time(), nullable=True),
            sa.Column("assignee_id", sa.String(128), nullable=True),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
            ),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["assignee_id"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
            sa.CheckConstraint(
                "task_type IN ('task', 'event', 'reminder', 'follow_up')",
                name="ck_calendar_day_tasks_type",
            ),
            sa.CheckConstraint(
                "status IN ('planned', 'in_progress', 'done', 'cancelled')",
                name="ck_calendar_day_tasks_status",
            ),
            sa.CheckConstraint(
                "end_time IS NULL OR start_time IS NOT NULL",
                name="ck_calendar_day_tasks_time_order_nulls",
            ),
        )

    existing = {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(TABLE)}
    for name, columns in INDEXES.items():
        if name not in existing:
            op.create_index(name, TABLE, columns)


def downgrade() -> None:
    bind = op.get_bind()
    existing = {idx["name"] for idx in sa.inspect(bind).get_indexes(TABLE)}
    for name in INDEXES:
        if name in existing:
            op.drop_index(name, table_name=TABLE)
    if TABLE in sa.inspect(bind).get_table_names():
        op.drop_table(TABLE)
