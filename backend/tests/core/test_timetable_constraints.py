"""ATTENDANCE-010: timetable integrity is enforced by the DB too."""

from app.models.enrollment import TimetableSlot


def test_unique_and_time_check_constraints_declared():
    from sqlalchemy import CheckConstraint, UniqueConstraint

    unique_names = {
        con.name
        for con in TimetableSlot.__table_args__
        if isinstance(con, UniqueConstraint)
    }
    assert "uq_timetable_section_day_start" in unique_names
    assert any(
        "end_time" in str(con.sqltext)
        for con in TimetableSlot.__table_args__
        if isinstance(con, CheckConstraint)
    )
