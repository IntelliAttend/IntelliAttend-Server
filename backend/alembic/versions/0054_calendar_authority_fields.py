"""Authority-decided calendar: reason, range, half-day, declaration metadata.

Revision ID: 0054_calendar_authority_fields
Revises: 0053_institution_clients

The old ``calendar_days`` row was a single, unnamed holiday date with no author,
no reason and no duration. This migration makes a calendar declaration rich
enough for an administrator to decide: which dates, why, how long, full day or
half day, at which scope, and who authorised it.

Existing rows are treated as authority declarations from the legacy holiday
screen (``source='authority'``); ``date`` remains the inclusive start of a
range, so all prior readers keep working.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0054_calendar_authority_fields"
down_revision: Union[str, None] = "0053_institution_clients"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(table)}


def _foreign_keys(table: str) -> set[str]:
    return {fk["name"] for fk in sa.inspect(op.get_bind()).get_foreign_keys(table)}


_NEW_COLUMNS = [
    ("reason_code", sa.String(30), dict(nullable=True)),
    ("notes", sa.Text(), dict(nullable=True)),
    ("ends_on", sa.Date(), dict(nullable=True)),
    ("is_half_day", sa.Boolean(), dict(nullable=False, server_default=sa.false())),
    ("half_day_part", sa.String(10), dict(nullable=True)),
    ("half_day_boundary_time", sa.Time(), dict(nullable=True)),
    ("source", sa.String(20), dict(nullable=False, server_default="authority")),
    ("declared_by", sa.String(128), dict(nullable=True)),
    (
        "declared_at",
        sa.DateTime(timezone=True),
        dict(nullable=True),
    ),
]


def upgrade() -> None:
    existing = _columns("calendar_days")
    for name, column_type, kwargs in _NEW_COLUMNS:
        if name not in existing:
            op.add_column("calendar_days", sa.Column(name, column_type, **kwargs))

    # All legacy rows were created by the old admin holiday screen.
    op.execute("UPDATE calendar_days SET source = 'authority' WHERE source IS NULL")

    if "fk_calendar_days_declared_by_users" not in _foreign_keys("calendar_days"):
        # SQLite cannot add a FK via ALTER TABLE; the ORM owns it there.
        if op.get_bind().dialect.name == "postgresql":
            op.create_foreign_key(
                "fk_calendar_days_declared_by_users",
                "calendar_days",
                "users",
                ["declared_by"],
                ["id"],
                ondelete="SET NULL",
            )

    if "ix_calendar_days_range" not in _indexes("calendar_days"):
        op.create_index(
            "ix_calendar_days_range",
            "calendar_days",
            ["institution_id", "date", "ends_on"],
        )


def downgrade() -> None:
    if "ix_calendar_days_range" in _indexes("calendar_days"):
        op.drop_index("ix_calendar_days_range", table_name="calendar_days")
    if "fk_calendar_days_declared_by_users" in _foreign_keys("calendar_days"):
        op.drop_constraint(
            "fk_calendar_days_declared_by_users", "calendar_days", type_="foreignkey"
        )
    existing = _columns("calendar_days")
    for name, _, _ in reversed(_NEW_COLUMNS):
        if name in existing:
            op.drop_column("calendar_days", name)
