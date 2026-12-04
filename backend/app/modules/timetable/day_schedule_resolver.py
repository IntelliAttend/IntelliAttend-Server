"""Day schedule resolver — single source of truth for calendar + timetable."""

from datetime import date

from app.core.timekernel.calendar import CalendarResolver
from app.core.timekernel.terms import TermResolver
from app.modules.timetable.resolver import TimetableResolver


class DayScheduleResolver:
    def __init__(self, session):
        self.session = session

    async def resolve(self, tenant_id: str, section_id: str, on_date: date, scopes=()) -> dict:
        cal = CalendarResolver(self.session)
        effective = await cal.effective_day(tenant_id, on_date, scopes=scopes)

        # Determine linked timetable version from calendar declaration (if any)
        from sqlalchemy import select

        from app.models.calendar_declaration import CalendarDeclaration

        decl_stmt = select(CalendarDeclaration).where(
            CalendarDeclaration.institution_id == tenant_id,
            CalendarDeclaration.starts_on <= on_date,
            (CalendarDeclaration.ends_on.is_(None)) | (CalendarDeclaration.ends_on >= on_date),
        )
        decls = (await self.session.scalars(decl_stmt)).all()
        linked_version_id = None
        for d in decls:
            if d.timetable_version_id:
                linked_version_id = d.timetable_version_id
                break

        tt = await TimetableResolver(self.session).resolve(tenant_id, section_id, on_date, scopes=scopes)

        # If a calendar declaration links a specific version, prefer it
        if linked_version_id:
            tt["version_id"] = linked_version_id
            # reload entries for that version
            from app.models.timetable_version import TimetableEntry

            e_res = await self.session.execute(
                select(TimetableEntry).where(
                    TimetableEntry.version_id == linked_version_id,
                    TimetableEntry.day_of_week == tt["timetable_weekday"],
                )
            )
            tt["entries"] = [
                {
                    "entry_id": e.id,
                    "entry_kind": e.entry_kind,
                    "day_of_week": e.day_of_week,
                    "period_id": e.period_id,
                    "period_number": e.period_number,
                    "course_code": e.course_code,
                    "faculty_id": e.faculty_id,
                    "room_id": e.room_id,
                    "slot_type": e.slot_type,
                    "is_lab": e.is_lab,
                    "exam_series_id": e.exam_series_id,
                }
                for e in e_res.scalars().all()
            ]

        return {
            "date": on_date.isoformat(),
            "day_state": effective.day_state,
            "is_working_day": effective.is_working_day,
            "is_teaching_day": effective.is_teaching_day,
            "kind": effective.kind,
            "follows_weekday": effective.follows_weekday,
            "timetable_date": effective.timetable_date.isoformat(),
            "timetable_weekday": effective.timetable_weekday,
            "term_id": tt.get("term_id"),
            "version_id": tt.get("version_id"),
            "version_no": tt.get("version_no"),
            "entries": tt.get("entries", []),
            "teaching_window_start": effective.teaching_window_start,
            "teaching_window_end": effective.teaching_window_end,
            "etag": tt.get("etag"),
            "reason": None if effective.is_working_day else "non_working_day",
        }
