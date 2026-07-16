"""Extend faculty_period_alerts alert_type constraint with new types.

Revision ID: 0020
Revises: 0019
Create Date: 2026-07-05
"""

from alembic import op


revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_period_alerts_type", "faculty_period_alerts", type_="check")
    op.create_check_constraint(
        "ck_period_alerts_type",
        "faculty_period_alerts",
        "alert_type IN ('pre_class_reminder', 'late_start_alert', 'assigned_alert', 'overdue_start_alert', 'admin_escalation')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_period_alerts_type", "faculty_period_alerts", type_="check")
    op.create_check_constraint(
        "ck_period_alerts_type",
        "faculty_period_alerts",
        "alert_type IN ('pre_class_reminder', 'late_start_alert')",
    )
