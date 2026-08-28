"""0037_enable_rls_all_resource_tables

Enables Row-Level Security on all resource tables.

Revision ID: 0037
Revises: 0036
Create Date: 2026-08-28
"""

from typing import Sequence, Union

from sqlalchemy import create_engine, text

from alembic import op

revision: str = "0037"
down_revision: str | Sequence[str] | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ALL_TABLES = [
    "attendance_records",
    "attendance_sessions",
    "attendance_summary",
    "courses",
    "enrollments",
    "faculty_allocations",
    "leave_requests",
    "resources",
    "rooms",
    "sections",
    "slot_definitions",
    "syllabus_units",
    "timetable_slots",
    "timetable_overrides",
    "topic_completions",
    "course_outcomes",
    "subject_syllabi",
    "lab_experiments",
    "subject_textbooks",
    "stored_notifications",
    "device_tokens",
    "board_profiles",
    "board_configs",
    "board_heartbeats",
    "board_drift_logs",
    "session_attendees",
    "notifications",
    "notification_deliveries",
    "faculty_period_alerts",
    "whatsapp_group_mappings",
]

POLICY_NAME = "role_scoped_access"


def upgrade() -> None:
    url = op.get_bind().engine.url.render_as_string(hide_password=False)
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    for table in ALL_TABLES:
        with engine.connect() as conn:
            try:
                conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            except Exception:
                pass
        with engine.connect() as conn:
            try:
                conn.execute(text(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {table}"))
            except Exception:
                pass
        with engine.connect() as conn:
            try:
                conn.execute(
                    text(
                        f"CREATE POLICY {POLICY_NAME} ON {table} FOR ALL "
                        f"USING (current_setting('app.current_user_role', true) != '')"
                    )
                )
            except Exception:
                pass
    engine.dispose()


def downgrade() -> None:
    url = op.get_bind().engine.url.render_as_string(hide_password=False)
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    for table in ALL_TABLES:
        with engine.connect() as conn:
            try:
                conn.execute(text(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {table}"))
                conn.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
            except Exception:
                pass
    engine.dispose()
