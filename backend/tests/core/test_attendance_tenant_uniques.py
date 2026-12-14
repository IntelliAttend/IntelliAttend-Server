"""DATABASE-012: attendance uniques are tenant-scoped."""

from app.models.attendance_session import AttendanceRecord, AttendanceSummary


def _constraint_columns(model):
    return {
        tuple(c.name for c in constraint.columns)
        for constraint in model.__table_args__
        if hasattr(constraint, "columns")
    }


def test_attendance_record_unique_includes_institution():
    cols = _constraint_columns(AttendanceRecord)
    assert ("institution_id", "session_id", "student_id") in cols


def test_attendance_summary_unique_includes_institution():
    cols = _constraint_columns(AttendanceSummary)
    assert (
        "institution_id", "student_id", "course_code",
        "section_id", "academic_year", "semester",
    ) in cols
