"""Add faculty_period_alerts table for automated class-start notifications.

Revision ID: 0017
Revises: 0016
Create Date: 2026-06-30
"""

from alembic import op
import sqlalchemy as sa


revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "faculty_period_alerts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("timetable_slot_id", sa.Integer(), sa.ForeignKey("timetable_slots.id"), nullable=False, index=True),
        sa.Column("faculty_id", sa.String(128), sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("institution_id", sa.String(36), sa.ForeignKey("institutions.id"), nullable=False, index=True),
        sa.Column("course_code", sa.String(20), nullable=False),
        sa.Column("section_id", sa.String(36), nullable=False),
        sa.Column("room_id", sa.String(36), nullable=True),
        sa.Column("alert_type", sa.String(20), nullable=False),
        sa.Column("trigger_minutes", sa.Integer(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_status", sa.String(20), nullable=False, server_default="sent"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("session_exists", sa.Boolean(), nullable=True),
        sa.Column("context_data", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_check_constraint(
        "ck_period_alerts_type",
        "faculty_period_alerts",
        "alert_type IN ('pre_class_reminder', 'late_start_alert')",
    )
    op.create_check_constraint(
        "ck_period_alerts_status",
        "faculty_period_alerts",
        "delivery_status IN ('sent', 'failed')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_period_alerts_type", "faculty_period_alerts", type_="check")
    op.drop_constraint("ck_period_alerts_status", "faculty_period_alerts", type_="check")
    op.drop_table("faculty_period_alerts")
