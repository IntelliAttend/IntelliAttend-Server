"""First-class examination sessions.

Revision ID: 0058_exam_sessions
Revises: 0057_calendar_sources

Adds a dated, timed, room-bound exam model so boards and mobile apps receive
resolved exam facts from the server instead of reading free-text payloads.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0058_exam_sessions"
down_revision: Union[str, None] = "0057_calendar_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "exam_sessions"
INDEXES = {
    "ix_exam_sessions_date": ["institution_id", "exam_date"],
    "ix_exam_sessions_room_date": ["institution_id", "room_id", "exam_date"],
    "ix_exam_sessions_declaration": ["declaration_id"],
}


def upgrade() -> None:
    if TABLE not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            TABLE,
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("declaration_id", sa.Integer(), nullable=True),
            sa.Column("exam_name", sa.String(120), nullable=False),
            sa.Column("series", sa.String(40), nullable=True),
            sa.Column("session_label", sa.String(40), nullable=True),
            sa.Column("syllabus", sa.String(120), nullable=True),
            sa.Column("course_code", sa.String(50), nullable=True),
            sa.Column("section_id", sa.String(50), nullable=True),
            sa.Column("exam_date", sa.Date(), nullable=False),
            sa.Column("start_time", sa.Time(), nullable=False),
            sa.Column("end_time", sa.Time(), nullable=False),
            sa.Column("seating_start_time", sa.Time(), nullable=True),
            sa.Column("seating_end_time", sa.Time(), nullable=True),
            sa.Column("room_id", sa.String(50), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="scheduled"),
            sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
            ),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(
                ["declaration_id"], ["calendar_declarations.id"], ondelete="SET NULL"
            ),
            sa.ForeignKeyConstraint(["room_id"], ["rooms.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
            sa.CheckConstraint("end_time > start_time", name="ck_exam_sessions_time_order"),
            sa.CheckConstraint(
                "status IN ('scheduled', 'published', 'cancelled')",
                name="ck_exam_sessions_status",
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
