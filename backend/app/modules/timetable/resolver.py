"""Timetable resolver — calendar-aware, effective-dated schedule resolution."""

from datetime import date, datetime

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.timekernel.calendar import CalendarResolver
from app.core.timekernel.scopes import ScopeRef
from app.core.timekernel.terms import TermResolver
from app.models.timetable_version import TimetableEntry, TimetableVersion


class TimetableResolver:
    def __init__(self, session):
        self.session = session

    async def resolve(self, tenant_id: str, section_id: str, on_date: date, scopes=()) -> dict:
        cal = CalendarResolver(self.session)
        effective = await cal.effective_day(tenant_id, on_date, scopes=scopes)
        timetable_date = effective.timetable_date

        # Resolve active term
        term = await TermResolver(self.session).current(tenant_id, on_date)
        term_id = term.id if term else None

        # Select published version with effective_from <= on_date
        version = None
        if term_id:
            res = await self.session.execute(
                select(TimetableVersion)
                .where(
                    TimetableVersion.section_id == section_id,
                    TimetableVersion.term_id == term_id,
                    TimetableVersion.status == "published",
                    TimetableVersion.effective_from.is_not(None),
                    TimetableVersion.effective_from <= on_date,
                )
                .order_by(TimetableVersion.effective_from.desc(), TimetableVersion.version_no.desc())
                .limit(1)
            )
            version = res.scalar_one_or_none()

        entries = []
        if version:
            e_res = await self.session.execute(
                select(TimetableEntry).where(
                    TimetableEntry.version_id == version.id,
                    TimetableEntry.day_of_week == timetable_date.isoweekday(),
                )
            )
            for e in e_res.scalars().all():
                # half-day window filter
                if effective.teaching_window_start is not None and e.period_number is not None:
                    # period numbers are 1-based; map to minutes via entry? skip for now
                    pass
                entries.append(
                    {
                        "entry_id": e.id,
                        "entry_kind": e.entry_kind,
                        "day_of_week": e.day_of_week,
                        "period_number": e.period_number,
                        "course_code": e.course_code,
                        "faculty_id": e.faculty_id,
                        "room_id": e.room_id,
                        "slot_type": e.slot_type,
                        "is_lab": e.is_lab,
                        "exam_series_id": e.exam_series_id,
                    }
                )

        # Legacy fallback if no published version
        if not version:
            from app.models.enrollment import TimetableSlot

            res = await self.session.execute(
                select(TimetableSlot).where(
                    TimetableSlot.section_id == section_id,
                    TimetableSlot.day_of_week == timetable_date.isoweekday(),
                )
            )
            for s in res.scalars().all():
                entries.append(
                    {
                        "entry_id": s.id,
                        "entry_kind": "class",
                        "day_of_week": s.day_of_week,
                        "period_number": None,
                        "course_code": s.course_code,
                        "faculty_id": s.faculty_id,
                        "room_id": s.room_id,
                        "slot_type": s.slot_type,
                        "is_lab": s.slot_type == "lab",
                        "exam_series_id": None,
                        "start_time": str(s.start_time),
                        "end_time": str(s.end_time),
                    }
                )

        return {
            "date": on_date.isoformat(),
            "is_teaching_day": effective.is_teaching_day,
            "kind": effective.kind,
            "follows_weekday": effective.follows_weekday,
            "timetable_date": timetable_date.isoformat(),
            "timetable_weekday": timetable_date.isoweekday(),
            "term_id": term_id,
            "version_id": version.id if version else None,
            "version_no": version.version_no if version else None,
            "entries": entries,
            "teaching_window_start": effective.teaching_window_start,
            "teaching_window_end": effective.teaching_window_end,
        }
