"""Fix kitchen_issues meal_type check to include snack sessions.

Revision ID: qa0060_fix_snack_issue_check
Revises: qa0059_snacks_management
Create Date: 2026-11-24

The 0059 expression accidentally kept the legacy three-meal list for
kitchen_issues. Snack issues were therefore rejected by PostgreSQL even though
the ORM model was correct. This migration replaces that constraint with the
six-session list while preserving the nullable value for legacy issues.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0060_fix_snack_issue_check"
down_revision = "qa0059_snacks_management"
branch_labels = None
depends_on = None

TABLE = "kitchen_issues"
NEW_CHECK = (
    "meal_type IS NULL OR meal_type IN ('BREAKFAST', 'MORNING_SNACK', 'LUNCH', "
    "'EVENING_SNACK', 'DINNER', 'SPECIAL_SNACK')"
)
OLD_CHECK = (
    "meal_type IS NULL OR meal_type IN ('BREAKFAST', 'LUNCH', 'DINNER')"
)


def _drop_existing_check() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            f"SELECT conname FROM pg_constraint "
            f"WHERE conrelid = '{TABLE}'::regclass AND contype = 'c' "
            f"AND pg_get_constraintdef(oid) LIKE '%meal_type%'"
        )
    ).fetchall()
    for row in rows:
        op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {row[0]}")


def upgrade() -> None:
    _drop_existing_check()
    op.create_check_constraint("ck_kitchen_issues_meal_type", TABLE, sa.text(NEW_CHECK))


def downgrade() -> None:
    conn = op.get_bind()
    count = conn.execute(
        sa.text(
            "SELECT count(*) FROM kitchen_issues WHERE meal_type IN "
            "('MORNING_SNACK', 'EVENING_SNACK', 'SPECIAL_SNACK')"
        )
    ).scalar_one()
    if count:
        raise RuntimeError(
            f"Cannot downgrade: {count} snack issues exist. Archive them first."
        )
    _drop_existing_check()
    op.create_check_constraint("ck_kitchen_issues_meal_type", TABLE, sa.text(OLD_CHECK))
