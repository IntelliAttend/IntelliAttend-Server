"""
Attendance Excel Export Service

Generates attendance Excel files in the same format as the college's Q7 Excel files.
Supports single section, multiple sections, year-based, and full export.
"""

import io
import logging
from datetime import date, datetime, timedelta

from openpyxl import Workbook
from openpyxl.styles import (
    Alignment,
    Border,
    Font,
    PatternFill,
    Side,
)
from openpyxl.utils import get_column_letter
from sqlalchemy import func, or_, select

from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.calendar_day import CalendarDay
from app.models.department import Section
from app.models.enrollment import Enrollment
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.modules.admin_reports.date_utils import local_date_to_utc_range, utc_to_local_date

logger = logging.getLogger(__name__)

MONTH_NAMES = {
    1: "JAN",
    2: "FEB",
    3: "MAR",
    4: "APR",
    5: "MAY",
    6: "JUN",
    7: "JULY",
    8: "AUG",
    9: "SEP",
    10: "OCT",
    11: "NOV",
    12: "DEC",
}


def get_working_days(start: date, end: date, holidays: set[date] | None = None) -> list[date]:
    """Get working days (Mon-Sat) excluding holidays."""
    if holidays is None:
        holidays = set()
    days = []
    d = start
    while d <= end:
        if d.weekday() != 6 and d not in holidays:
            days.append(d)
        d += timedelta(days=1)
    return days


async def get_resolved_working_days(
    session,
    institution_id: str | None,
    start: date,
    end: date,
    scopes: tuple = (),
) -> list[date]:
    """Working days from the calendar kernel, not a hardcoded Mon–Sat rule.

    Weekly off-days come from ``time_patterns.working_days``; ``calendar_days``
    can turn a weekly off into a teaching day, or a weekday into a holiday,
    at any scope. ``follows_day`` substitution is honoured.
    """
    from app.core.time import date_range
    from app.core.timekernel import CalendarResolver, TimePatternResolver

    if not institution_id:
        return get_working_days(start, end)

    patterns = TimePatternResolver(session)
    calendar = CalendarResolver(session)
    result: list[date] = []
    for day in date_range(start, end):
        pattern = await patterns.pattern_for(institution_id, day, scopes)
        effective = await calendar.effective_day(
            institution_id, day, scopes, pattern.working_days
        )
        if effective.is_teaching_day:
            result.append(day)
    return result


async def get_holidays_for_range(
    session, institution_id: str | None, start: date, end: date
) -> set[date]:
    """Fetch institution holidays from DB for the given date range."""
    if not institution_id:
        return set()
    try:
        stmt = scope_select(select(CalendarDay.date), CalendarDay).where(
            CalendarDay.institution_id == institution_id,
            CalendarDay.kind == "holiday",
            CalendarDay.scope_type == "institution",
            CalendarDay.date >= start,
            CalendarDay.date <= end,
        )
        result = await session.execute(stmt)
        return {row[0] for row in result.all()}
    except Exception:
        logger.debug("calendar_days table not available, skipping holiday filter")
        return set()


def group_days_by_month(days: list[date]) -> dict[tuple[int, int], list[date]]:
    groups: dict[tuple[int, int], list[date]] = {}
    for d in days:
        groups.setdefault((d.year, d.month), []).append(d)
    return groups


def _parse_date(val) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        return datetime.fromisoformat(val).date()
    return None


async def _get_section_students(
    session, section_id: str, student_filter: str = "active"
) -> list[dict]:
    enrollment_status = (
        ["active"]
        if student_filter == "active"
        else (["dropped"] if student_filter == "detained" else ["active", "dropped"])
    )
    stmt = (
        scope_select(select(User, StudentProfile), User)
        .join(StudentProfile, User.id == StudentProfile.user_id)
        .join(Enrollment, Enrollment.student_id == User.id)
        .where(
            Enrollment.section_id == section_id,
            Enrollment.status.in_(enrollment_status),
            User.is_active == True,
            StudentProfile.deleted_at.is_(None),
        )
        .distinct()
        .order_by(StudentProfile.roll_number)
    )
    result = await session.execute(stmt)
    students = []
    seen = set()
    for user, profile in result:
        if user.id not in seen:
            seen.add(user.id)
            students.append(
                {
                    "user_id": user.id,
                    "name": user.name or "",
                    "roll_number": profile.roll_number or "",
                }
            )
    return students


async def _get_attendance_map(
    session, section_id: str, start_dt: datetime, end_dt: datetime
) -> dict[str, dict[str, str]]:
    # Accept any session where attendance was submitted or formally closed
    session_stmt = scope_select(select(AttendanceSession), AttendanceSession).where(
        AttendanceSession.section_id == section_id,
        AttendanceSession.started_at >= start_dt,
        AttendanceSession.started_at < end_dt,
        or_(
            AttendanceSession.status == "CLOSED",
            AttendanceSession.submitted_at.isnot(None),
        ),
    )
    sessions_result = await session.execute(session_stmt)
    all_sessions = sessions_result.scalars().all()

    all_session_ids = [s.id for s in all_sessions]
    attendance_map: dict[str, dict[str, str]] = {}

    if not all_session_ids:
        return attendance_map

    record_stmt = scope_select(select(AttendanceRecord), AttendanceRecord).where(AttendanceRecord.session_id.in_(all_session_ids))
    records_result = await session.execute(record_stmt)
    all_records = records_result.scalars().all()

    session_lookup = {s.id: s for s in all_sessions}
    for rec in all_records:
        s_obj = session_lookup.get(rec.session_id)
        if s_obj and s_obj.started_at:
            local_d = utc_to_local_date(s_obj.started_at)
            date_key = local_d.isoformat()
            if date_key not in attendance_map:
                attendance_map[date_key] = {}
            if attendance_map[date_key].get(rec.student_id) != "present":
                attendance_map[date_key][rec.student_id] = rec.status

    return attendance_map


def _build_sheet(
    ws,
    section_name: str,
    students: list[dict],
    working_days: list[date],
    attendance_map: dict[str, dict[str, str]],
):
    month_groups = group_days_by_month(working_days)
    sorted_months = sorted(month_groups.keys())

    start_str = working_days[0].strftime("%d-%m-%Y") if working_days else ""
    end_str = working_days[-1].strftime("%d-%m-%Y") if working_days else ""
    title = f"{section_name} OVERALL ATTENDANCE REPORT({start_str} TO {end_str})"

    total_cols = 3 + len(working_days) + len(sorted_months) + 2
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    ws.cell(row=1, column=1, value=title).font = Font(bold=True, size=14)
    ws.cell(row=1, column=1).alignment = Alignment(horizontal="center")

    headers = ["S.NO", "ROLLNO", "STUDENT NAME"]
    day_col_map = {}
    for d in working_days:
        headers.append(d.strftime("%Y-%m-%d"))
        day_col_map[d] = len(headers)

    month_col_map: dict[tuple[int, int], int] = {}
    for key in sorted_months:
        year, month = key
        month_name = MONTH_NAMES.get(month, str(month))
        count = len(month_groups[key])
        headers.append(f"{month_name}\nTOTAL\n({count})")
        month_col_map[key] = len(headers)

    headers.append(f"TOTAL\n({len(working_days)})")
    total_col = len(headers)
    headers.append("%")
    pct_col = len(headers)

    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=10)
    thin = Border(
        left=Side(style="thin"),
        right=Side(style="thin"),
        top=Side(style="thin"),
        bottom=Side(style="thin"),
    )

    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=2, column=ci, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = thin

    for idx, student in enumerate(students):
        row = idx + 3
        ws.cell(row=row, column=1, value=idx + 1).border = thin
        ws.cell(row=row, column=2, value=student["roll_number"]).border = thin
        ws.cell(row=row, column=3, value=student["name"]).border = thin

        monthly_present: dict[tuple[int, int], int] = {}
        total_present = 0
        days_with_session = 0

        for d in working_days:
            col = day_col_map[d]
            date_key = d.isoformat()
            day_att = attendance_map.get(date_key, {})
            status = day_att.get(student["user_id"])

            if status == "present":
                mk = (d.year, d.month)
                monthly_present[mk] = monthly_present.get(mk, 0) + 1
                total_present += 1
                days_with_session += 1
                val = monthly_present[mk]
            elif day_att:
                # Session existed but student has no record → absent
                days_with_session += 1
                val = "AB"  # type: ignore[assignment]
            else:
                # No session recorded for this day at all
                val = "NR"  # type: ignore[assignment]

            cell = ws.cell(row=row, column=col, value=val)
            cell.alignment = Alignment(horizontal="center")
            cell.border = thin
            if val == "AB":
                cell.font = Font(color="FF0000")
            elif val == "NR":
                cell.font = Font(color="94A3B8")

        for key in sorted_months:
            cell = ws.cell(row=row, column=month_col_map[key], value=monthly_present.get(key, 0))
            cell.alignment = Alignment(horizontal="center")
            cell.border = thin
            cell.font = Font(bold=True)

        cell = ws.cell(row=row, column=total_col, value=total_present)
        cell.alignment = Alignment(horizontal="center")
        cell.border = thin
        cell.font = Font(bold=True)

        # Percentage based only on days with actual sessions (exclude NR days)
        pct = round((total_present / days_with_session) * 100, 3) if days_with_session > 0 else 0
        cell = ws.cell(row=row, column=pct_col, value=pct)
        cell.alignment = Alignment(horizontal="center")
        cell.border = thin

    ws.column_dimensions["A"].width = 6
    ws.column_dimensions["B"].width = 15
    ws.column_dimensions["C"].width = 30
    for ci in range(4, pct_col + 1):
        ws.column_dimensions[get_column_letter(ci)].width = 12


async def generate_attendance_excel(
    section_ids: list[str],
    start_date: date,
    end_date: date,
    student_filter: str = "active",
    institution_id: str | None = None,
) -> bytes:
    """Generate attendance Excel for one or more sections.

    If multiple sections, creates one sheet per section in the same workbook.
    """
    factory = get_session_factory()
    async with factory() as session:
        # Resolve teaching days through the calendar kernel: weekly off-days,
        # scoped holidays, working overrides and follows_day all apply.
        working_days = await get_resolved_working_days(
            session, institution_id, start_date, end_date
        )
        if not working_days:
            raise ValueError("No working days in the selected date range")

        # Convert local date range to UTC boundaries for DB queries
        start_dt, _ = local_date_to_utc_range(start_date)
        _, end_dt = local_date_to_utc_range(end_date + timedelta(days=1))

        wb = Workbook()
        first = True
        used_titles: set[str] = set()

        for section_id in section_ids:
            section = guard_fetch_or_none(await session.get(Section, section_id))
            if not section:
                logger.warning("Section %s not found, skipping", section_id)
                continue

            students = await _get_section_students(session, section_id, student_filter)
            if not students:
                logger.warning("No students in section %s, skipping", section_id)
                continue

            attendance_map = await _get_attendance_map(session, section_id, start_dt, end_dt)

            # API-012: sanitise and de-duplicate tenant-owned section names.
            from app.core.excel_titles import safe_sheet_name

            title = safe_sheet_name(section.name, used_titles)
            if first:
                ws = wb.active
                ws.title = title
                first = False
            else:
                ws = wb.create_sheet(title=title)

            _build_sheet(ws, section.name, students, working_days, attendance_map)

        if first:
            raise ValueError("No valid sections found with students")

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        return output.getvalue()


async def list_sections_for_export(
    year: str | None = None,
    section_ids: set[str] | None = None,
) -> list[dict]:
    """List sections available for export, optionally filtered by year."""
    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(Section), Section).order_by(Section.name)
        if year:
            stmt = stmt.where(Section.academic_year == year)
        if section_ids:
            stmt = stmt.where(Section.id.in_(section_ids))
        result = await session.execute(stmt)
        sections = result.scalars().all()

        out = []
        for sec in sections:
            count_stmt = select(func.count(func.distinct(Enrollment.student_id))).where(
                Enrollment.section_id == sec.id, Enrollment.status == "active"
            )
            count_result = await session.execute(count_stmt)
            student_count = count_result.scalar() or 0

            out.append(
                {
                    "id": sec.id,
                    "name": sec.name,
                    "academic_year": sec.academic_year,
                    "semester": sec.semester,
                    "student_count": student_count,
                }
            )
        return out
