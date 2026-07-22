"""Add P0 to notification priority check constraint.

Revision ID: 0016
Revises: 0015
Create Date: 2026-06-30
"""

from alembic import op


revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Drop the old constraint
    op.drop_constraint("ck_notifications_priority", "notifications", type_="check")
    # Recreate with 'P0' added
    op.create_check_constraint(
        "ck_notifications_priority",
        "notifications",
        "priority IN ('P0','P1','P2','P3')",
    )

    # Also drop the preference constraint
    op.drop_constraint("ck_preferences_priority_min", "notification_preferences", type_="check")
    op.create_check_constraint(
        "ck_preferences_priority_min",
        "notification_preferences",
        "priority_min IN ('P0','P1','P2','P3')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_notifications_priority", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_priority",
        "notifications",
        "priority IN ('P1','P2','P3')",
    )

    op.drop_constraint("ck_preferences_priority_min", "notification_preferences", type_="check")
    op.create_check_constraint(
        "ck_preferences_priority_min",
        "notification_preferences",
        "priority_min IN ('P1','P2','P3')",
    )
