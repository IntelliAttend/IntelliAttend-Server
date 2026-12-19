"""Student Expenses Portal: student_expenses_admin persona + wider users.role.

Revision ID: qa0105_student_expenses_portal
Revises: qa0104_student_expenses
Create Date: 2026-12-11

Adds the `student_expenses_admin` persona to the assignment check constraint
and widens `users.role` so the portal role fits. No new tables; portal users
are ordinary tenant users provisioned through Firebase Admin by Super Admin.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0105_student_expenses_portal"
down_revision = "qa0104_student_expenses"
branch_labels = None
depends_on = None

_BASE_PERSONAS = (
    "'principal', 'admin', 'hod', 'faculty', 'student', 'registrar', "
    "'accounts', 'exam_cell', 'watchman', 'store_keeper', 'warden', "
    "'accounts_admin', 'accounts_accountant', 'accounts_manager', "
    "'accounts_auditor', 'accounts_read_only', 'hostel_admin', "
    "'kitchen_manager', 'viewer'"
)
OLD_PERSONAS = _BASE_PERSONAS
NEW_PERSONAS = _BASE_PERSONAS + ", 'student_expenses_admin'"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE user_role_assignments DROP CONSTRAINT IF EXISTS ck_user_role_assignments_persona"
    )
    op.create_check_constraint(
        "ck_user_role_assignments_persona",
        "user_role_assignments",
        f"persona IN ({NEW_PERSONAS})",
    )
    # The analytics view depends on users.role; drop it around the widen.
    op.execute("DROP VIEW IF EXISTS analytics.v_faculty_attendance")
    op.alter_column("users", "role", existing_type=sa.String(20), type_=sa.String(40), existing_nullable=False)
    op.execute("""CREATE VIEW analytics.v_faculty_attendance AS
 SELECT u.id AS faculty_id,
    u.name AS faculty_name,
    u.email,
    fp.employee_id,
    fp.department_id,
    d.name AS department_name,
    s.id AS session_id,
    s.course_code,
    c.name AS course_title,
    s.section_id,
    (s.created_at)::date AS session_date,
    s.started_at,
    s.ended_at,
    s.status AS session_status,
    count(r.id) AS total_students,
    count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)) AS present_count,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS attendance_pct
   FROM (((((public.users u
     JOIN public.faculty_profiles fp ON (((fp.user_id)::text = (u.id)::text)))
     LEFT JOIN public.departments d ON (((d.id)::text = (fp.department_id)::text)))
     JOIN public.attendance_sessions s ON (((s.faculty_id)::text = (u.id)::text)))
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
     LEFT JOIN public.attendance_records r ON (((r.session_id)::text = (s.id)::text)))
  WHERE ((u.deleted_at IS NULL) AND ((u.role)::text = 'faculty'::text))
  GROUP BY u.id, u.name, u.email, fp.employee_id, fp.department_id, d.name, s.id, s.course_code, c.name, s.section_id, s.created_at, s.started_at, s.ended_at, s.status
  ORDER BY s.created_at DESC;""")


def downgrade() -> None:
    op.execute(
        "DELETE FROM user_role_assignments WHERE persona = 'student_expenses_admin'"
    )
    op.execute(
        "ALTER TABLE user_role_assignments DROP CONSTRAINT IF EXISTS ck_user_role_assignments_persona"
    )
    op.create_check_constraint(
        "ck_user_role_assignments_persona",
        "user_role_assignments",
        f"persona IN ({OLD_PERSONAS})",
    )
    op.execute("DROP VIEW IF EXISTS analytics.v_faculty_attendance")
    op.alter_column("users", "role", existing_type=sa.String(40), type_=sa.String(20), existing_nullable=False)
    op.execute("""CREATE VIEW analytics.v_faculty_attendance AS
 SELECT u.id AS faculty_id,
    u.name AS faculty_name,
    u.email,
    fp.employee_id,
    fp.department_id,
    d.name AS department_name,
    s.id AS session_id,
    s.course_code,
    c.name AS course_title,
    s.section_id,
    (s.created_at)::date AS session_date,
    s.started_at,
    s.ended_at,
    s.status AS session_status,
    count(r.id) AS total_students,
    count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)) AS present_count,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS attendance_pct
   FROM (((((public.users u
     JOIN public.faculty_profiles fp ON (((fp.user_id)::text = (u.id)::text)))
     LEFT JOIN public.departments d ON (((d.id)::text = (fp.department_id)::text)))
     JOIN public.attendance_sessions s ON (((s.faculty_id)::text = (u.id)::text)))
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
     LEFT JOIN public.attendance_records r ON (((r.session_id)::text = (s.id)::text)))
  WHERE ((u.deleted_at IS NULL) AND ((u.role)::text = 'faculty'::text))
  GROUP BY u.id, u.name, u.email, fp.employee_id, fp.department_id, d.name, s.id, s.course_code, c.name, s.section_id, s.created_at, s.started_at, s.ended_at, s.status
  ORDER BY s.created_at DESC;""")
