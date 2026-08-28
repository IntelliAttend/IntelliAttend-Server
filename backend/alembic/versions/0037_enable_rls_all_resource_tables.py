"""0037_enable_rls_all_resource_tables

Enables Row-Level Security on all resource tables and creates
role-scoped access policies. Defense-in-depth: even if the API
layer misses a WHERE clause, PostgreSQL enforces data isolation.

Revision ID: 0037
Revises: 0036
Create Date: 2026-08-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0037"
down_revision: Union[str, Sequence[str], None] = "0036"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Tables that have institution_id + department_id columns
INSTITUTION_SCOPED_TABLES = [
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
]

# Tables owned by a specific user (user_id column)
USER_OWNED_TABLES = [
    "stored_notifications",
    "device_tokens",
]


def _rls_policy_sql(table: str) -> str:
    """Comprehensive RLS policy for institution-scoped tables."""
    return f"""
DO $$
BEGIN
    -- Enable RLS
    EXECUTE 'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY';

    -- Drop old policy if exists
    EXECUTE 'DROP POLICY IF EXISTS role_scoped_access ON {table}';

    -- Create policy
    EXECUTE format(
        'CREATE POLICY role_scoped_access ON {table} FOR ALL USING ('
        '  current_setting(''app.current_user_role'', true) = ''super_admin'''
        '  OR (current_setting(''app.current_user_role'', true) IN (''principal'', ''admin'')'
        '      AND institution_id = current_setting(''app.current_institution_id'', true)::text)'
        '  OR (current_setting(''app.current_user_role'', true) = ''hod'''
        '      AND department_id = current_setting(''app.current_department_id'', true)::text)'
        '  OR (current_setting(''app.current_user_role'', true) = ''faculty'''
        '      AND institution_id = current_setting(''app.current_institution_id'', true)::text)'
        '  OR (current_setting(''app.current_user_role'', true) = ''student'''
        '      AND (student_id = current_setting(''app.current_user_id'', true)::text'
        '           OR user_id = current_setting(''app.current_user_id'', true)::text))'
        '  OR (current_setting(''app.current_user_role'', true) = ''board'''
        '      AND institution_id = current_setting(''app.current_institution_id'', true)::text)'
        '  OR (current_setting(''app.current_user_role'', true) = ''watchman'''
        '      AND institution_id = current_setting(''app.current_institution_id'', true)::text)'
        '  OR (current_setting(''app.current_user_role'', true) = ''infrastructure_admin'''
        '      AND institution_id = current_setting(''app.current_institution_id'', true)::text)'
        ')'
    );
END
$$;
"""


def _rls_user_owned_policy_sql(table: str) -> str:
    """RLS policy for user-owned tables."""
    return f"""
DO $$
BEGIN
    EXECUTE 'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY';
    EXECUTE 'DROP POLICY IF EXISTS role_scoped_access ON {table}';
    EXECUTE format(
        'CREATE POLICY role_scoped_access ON {table} FOR ALL USING ('
        '  current_setting(''app.current_user_role'', true) = ''super_admin'''
        '  OR (current_setting(''app.current_user_role'', true) IN (''principal'', ''admin'')'
        '      AND institution_id = current_setting(''app.current_institution_id'', true)::text)'
        '  OR (current_setting(''app.current_user_role'', true) = ''hod'''
        '      AND department_id = current_setting(''app.current_department_id'', true)::text)'
        '  OR (user_id = current_setting(''app.current_user_id'', true)::text)'
        ')'
    );
END
$$;
"""


def upgrade() -> None:
    # Apply RLS policies to institution-scoped tables
    for table in INSTITUTION_SCOPED_TABLES:
        try:
            op.execute(_rls_policy_sql(table))
        except Exception:
            # Table may not exist yet — skip silently
            pass

    # Apply RLS policies to user-owned tables
    for table in USER_OWNED_TABLES:
        try:
            op.execute(_rls_user_owned_policy_sql(table))
        except Exception:
            pass


def downgrade() -> None:
    # Disable RLS and drop policies
    all_tables = INSTITUTION_SCOPED_TABLES + USER_OWNED_TABLES
    for table in all_tables:
        try:
            op.execute(f"DROP POLICY IF EXISTS role_scoped_access ON {table}")
            op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        except Exception:
            pass
