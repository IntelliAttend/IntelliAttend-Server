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
    op.execute("DROP VIEW IF EXISTS analytics.v_course_attendance")
    op.execute("DROP VIEW IF EXISTS analytics.v_daily_summary")
    op.execute("DROP VIEW IF EXISTS analytics.v_faculty_attendance")
    op.execute("DROP VIEW IF EXISTS analytics.v_student_attendance")
    op.alter_column("users", "role", existing_type=sa.String(20), type_=sa.String(40), existing_nullable=False)
    op.execute("""CREATE VIEW analytics.v_course_attendance AS
 SELECT s.course_code,
    c.name AS course_title,
    c.credits,
    c.department_id,
    d.name AS department_name,
    s.section_id,
    sect.name AS section_name,
    count(DISTINCT s.id) AS total_sessions,
    count(DISTINCT r.id) AS total_records,
    count(DISTINCT r.student_id) AS enrolled_students,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS overall_attendance_pct
   FROM ((((public.attendance_sessions s
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
     LEFT JOIN public.departments d ON (((d.id)::text = (c.department_id)::text)))
     LEFT JOIN public.sections sect ON (((sect.id)::text = (s.section_id)::text)))
     LEFT JOIN public.attendance_records r ON (((r.session_id)::text = (s.id)::text)))
  GROUP BY s.course_code, c.name, c.credits, c.department_id, d.name, s.section_id, sect.name
  ORDER BY s.course_code, s.section_id;""")
    op.execute("""CREATE VIEW analytics.v_daily_summary AS
 SELECT (s.created_at)::date AS session_date,
    s.course_code,
    c.name AS course_title,
    s.section_id,
    count(DISTINCT s.id) AS sessions_conducted,
    count(DISTINCT r.student_id) AS unique_students,
    count(r.id) AS total_records,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS daily_attendance_pct
   FROM ((public.attendance_sessions s
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
     LEFT JOIN public.attendance_records r ON (((r.session_id)::text = (s.id)::text)))
  WHERE ((s.status)::text = 'completed'::text)
  GROUP BY ((s.created_at)::date), s.course_code, c.name, s.section_id
  ORDER BY ((s.created_at)::date) DESC;""")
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
    op.execute("""CREATE VIEW analytics.v_student_attendance AS
 SELECT u.id AS student_id,
    u.name AS student_name,
    u.email,
    sp.roll_number,
    sp.section_id,
    sp.department_id,
    d.name AS department_name,
    s.course_code,
    c.name AS course_title,
    count(r.id) AS total_sessions,
    count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)) AS attended_sessions,
    round(((100.0 * (count(r.id) FILTER (WHERE ((r.status)::text = 'present'::text)))::numeric) / (NULLIF(count(r.id), 0))::numeric), 2) AS attendance_pct,
    count(r.id) FILTER (WHERE ((r.status)::text = 'late'::text)) AS late_sessions
   FROM (((((public.users u
     JOIN public.student_profiles sp ON (((sp.user_id)::text = (u.id)::text)))
     LEFT JOIN public.departments d ON (((d.id)::text = (sp.department_id)::text)))
     JOIN public.attendance_records r ON (((r.student_id)::text = (u.id)::text)))
     JOIN public.attendance_sessions s ON (((s.id)::text = (r.session_id)::text)))
     JOIN public.courses c ON (((c.code)::text = (s.course_code)::text)))
  WHERE ((u.deleted_at IS NULL) AND ((u.role)::text = 'student'::text))
  GROUP BY u.id, u.name, u.email, sp.roll_number, sp.section_id, sp.department_id, d.name, s.course_code, c.name
  ORDER BY u.name;""")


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
    op.execute("DROP VIEW IF EXISTS analytics.v_course_attendance")
    op.execute("DROP VIEW IF EXISTS analytics.v_daily_summary")
    op.execute("DROP VIEW IF EXISTS analytics.v_faculty_attendance")
    op.execute("DROP VIEW IF EXISTS analytics.v_student_attendance")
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
