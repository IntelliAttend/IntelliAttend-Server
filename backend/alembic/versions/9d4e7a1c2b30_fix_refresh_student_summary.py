"""Fix refresh_student_summary for the hardened attendance schema.

The trigger function wrote the 9-character literal '2025-2026' into
attendance_summary.academic_year varchar(7) and omitted the NOT NULL
institution_id column. Every attendance_records insert therefore failed inside
the trigger, which is why board marks were reported as submitted but no
records were persisted. Derive academic year, semester and institution from the
owning attendance session instead.
"""

from typing import Sequence, Union

revision: str = "9d4e7a1c2b30"
down_revision: str | Sequence[str] | None = "3c722ea4859f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_FIXED = """
CREATE OR REPLACE FUNCTION public.refresh_student_summary(
    p_student_id character varying DEFAULT NULL::character varying
) RETURNS void LANGUAGE plpgsql AS $function$
BEGIN
    IF p_student_id IS NULL THEN
        TRUNCATE attendance_summary;
        INSERT INTO attendance_summary
            (student_id, course_code, section_id, total_sessions, attended_sessions,
             attendance_percentage, academic_year, semester, institution_id)
        SELECT
            r.student_id, s.course_code, s.section_id,
            COUNT(*), COUNT(*) FILTER (WHERE r.status = 'present'),
            ROUND(100.0 * COUNT(*) FILTER (WHERE r.status = 'present') / NULLIF(COUNT(*), 0), 2),
            COALESCE(s.academic_year, '2026-27'),
            COALESCE(s.semester, 'I-Sem'),
            s.institution_id
        FROM attendance_records r
        JOIN attendance_sessions s ON s.id = r.session_id
        GROUP BY r.student_id, s.course_code, s.section_id,
                 s.academic_year, s.semester, s.institution_id;
    ELSE
        DELETE FROM attendance_summary WHERE student_id = p_student_id;
        INSERT INTO attendance_summary
            (student_id, course_code, section_id, total_sessions, attended_sessions,
             attendance_percentage, academic_year, semester, institution_id)
        SELECT
            r.student_id, s.course_code, s.section_id,
            COUNT(*), COUNT(*) FILTER (WHERE r.status = 'present'),
            ROUND(100.0 * COUNT(*) FILTER (WHERE r.status = 'present') / NULLIF(COUNT(*), 0), 2),
            COALESCE(s.academic_year, '2026-27'),
            COALESCE(s.semester, 'I-Sem'),
            s.institution_id
        FROM attendance_records r
        JOIN attendance_sessions s ON s.id = r.session_id
        WHERE r.student_id = p_student_id
        GROUP BY r.student_id, s.course_code, s.section_id,
                 s.academic_year, s.semester, s.institution_id;
    END IF;
END;
$function$;
"""


def upgrade() -> None:
    import sqlalchemy as sa

    from alembic import op

    op.execute(sa.text(_FIXED))
    op.execute(sa.text("select refresh_student_summary(NULL)"))


def downgrade() -> None:
    """The previous function could not write a valid row; no safe restore."""
