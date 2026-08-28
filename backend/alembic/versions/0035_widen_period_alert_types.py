"""widen faculty_period_alerts alert_type check

Revision ID: 0035_widen_period_alert_types
Revises: 0034_create_leave_requests
Create Date: 2026-08-26

The service emits five alert types; the original check allowed only two,
causing every overdue-start / assigned / escalation alert insert to fail
with CheckViolationError (41 failures in 24h on prod).
"""

import sqlalchemy as sa

from alembic import op

revision = "0035_widen_period_alert_types"
down_revision = "0034_create_leave_requests"
branch_labels = None
depends_on = None

TABLE = "faculty_period_alerts"
OLD_NAME = "ck_faculty_period_alerts_ck_period_alerts_type"
NEW_NAME = "ck_faculty_period_alerts_alert_type"

ALLOWED = (
    "pre_class_reminder",
    "late_start_alert",
    "overdue_start_alert",
    "assigned_alert",
    "reassigned_alert",
    "admin_escalation",
)


def upgrade() -> None:
    conn = op.get_bind()
    result = conn.execute(
        sa.text(
            f"SELECT conname FROM pg_constraint "
            f"WHERE conrelid = '{TABLE}'::regclass AND contype = 'c' "
            f"AND pg_get_constraintdef(oid) LIKE '%alert_type%'"
        ),
    )
    row = result.fetchone()
    if row:
        op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {row[0]}")

    op.create_check_constraint(
        NEW_NAME,
        TABLE,
        sa.text(
            "alert_type::text = ANY (ARRAY[{}]::varchar[])".format(
                ", ".join(f"'{t}'" for t in ALLOWED)
            )
        ),
    )


def downgrade() -> None:
    # Restore original two-type check (may fail if disallowed rows exist).
    op.drop_constraint(NEW_NAME, TABLE, type_="check")
    op.create_check_constraint(
        OLD_NAME,
        TABLE,
        "alert_type::text = ANY (ARRAY['pre_class_reminder'::varchar, 'late_start_alert'::varchar])",
    )
