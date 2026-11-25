"""Tenant-configured scheduled actions on the timeline.

Revision ID: 0060_calendar_actions
Revises: 0058_exam_sessions

Adds time/event/threshold-triggered actions with typed payloads and module
gating, so one tenant can disable SmartBoard scheduling while another enables
kitchen reorder or result-release workflows without code changes.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0060_calendar_actions"
down_revision: Union[str, None] = "0058_exam_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "calendar_actions"
INDEXES = {
    "ix_calendar_actions_due": ["institution_id", "trigger_date", "trigger_time"],
    "ix_calendar_actions_source": ["institution_id", "source_code"],
    "ix_calendar_actions_type": ["institution_id", "action_type"],
}


def upgrade() -> None:
    if TABLE not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            TABLE,
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("action_type", sa.String(40), nullable=False),
            sa.Column("module_code", sa.String(30), nullable=False),
            sa.Column("trigger_type", sa.String(20), nullable=False, server_default="time"),
            sa.Column("trigger_date", sa.Date(), nullable=True),
            sa.Column("trigger_time", sa.Time(), nullable=True),
            sa.Column("source_code", sa.String(30), nullable=True),
            sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"),
            sa.Column("scope_id", sa.String(50), nullable=True),
            sa.Column("conditions", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("status", sa.String(20), nullable=False, server_default="published"),
            sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("authority_roles", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("last_dispatched_on", sa.Date(), nullable=True),
            sa.Column("dispatch_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
            ),
            sa.CheckConstraint(
                "trigger_type IN ('time', 'calendar_event', 'threshold')",
                name="ck_calendar_actions_trigger",
            ),
            sa.CheckConstraint(
                "status IN ('draft', 'published', 'paused', 'cancelled')",
                name="ck_calendar_actions_status",
            ),
            sa.CheckConstraint(
                "trigger_type <> 'time' OR (trigger_date IS NOT NULL AND trigger_time IS NOT NULL)",
                name="ck_calendar_actions_time_fields",
            ),
            sa.CheckConstraint(
                "trigger_type <> 'calendar_event' OR source_code IS NOT NULL",
                name="ck_calendar_actions_source_field",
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
