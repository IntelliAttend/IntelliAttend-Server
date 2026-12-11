"""Timetable resolver — calendar-aware, effective-dated schedule resolution."""

from datetime import date, datetime

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.core.timekernel.calendar import CalendarResolver
from app.core.timekernel.patterns import TimePatternResolver
from app.core.timekernel.scopes import ScopeRef
from app.core.timekernel.terms import TermResolver
from app.models.period_grid import Period
from app.models.timetable_version import TimetableEntry, TimetableEntryOverride, TimetableVersion


class TimetableResolver:
    def __init__(self, session):
        self.session = session

    async def resolve(self, tenant_id: str, section_id: str, on_date: date, scopes=()) -> dict:
        cal = CalendarResolver(self.session)
        effective = await cal.effective_day(tenant_id, on_date, scopes=scopes)
        timetable_date = effective.timetable_date
        pattern = await TimePatternResolver(self.session).pattern_for(tenant_id, on_date, scopes=scopes)

        # Resolve active term
        term = await TermResolver(self.session).current(tenant_id, on_date)
        term_id = term.id if term else None

        if effective.kind == "exam":
            allowed_kinds = {"exam", "duty"}
        elif effective.kind == "event":
            allowed_kinds = {"event", "duty"}
        else:
            allowed_kinds = {"class"}

        # Select published version with effective_from <= on_date
        version = None
        if term_id:
            res = await self.session.execute(
                scope_select(select(TimetableVersion), TimetableVersion)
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
        reason = "ok"
        dropped_by_window = 0
        dropped_by_kind = 0
        # resolve grid id
        grid_id = version.grid_id if version else pattern.grid_id
        periods_by_id = {}
        periods_by_number = {}
        if grid_id:
            p_res = await self.session.execute(
                select(Period).where(Period.grid_id == grid_id)
            )
            for p in p_res.scalars().all():
                periods_by_id[p.id] = p
                periods_by_number[p.period_number] = p

        def within_window(p: Period | None) -> bool:
            if p is None:
                return True
            if effective.teaching_window_start is None or effective.teaching_window_end is None:
                return True
            start = p.start_time.hour * 60 + p.start_time.minute
            end = p.end_time.hour * 60 + p.end_time.minute
            return start >= effective.teaching_window_start and end <= effective.teaching_window_end

        if version:
            e_res = await self.session.execute(
                select(TimetableEntry).where(
                    TimetableEntry.version_id == version.id,
                    TimetableEntry.day_of_week == timetable_date.isoweekday(),
                )
            )
            for e in e_res.scalars().all():
                if e.entry_kind not in allowed_kinds:
                    dropped_by_kind += 1
                    continue
                period = None
                if e.period_id is not None:
                    period = periods_by_id.get(e.period_id)
                elif e.period_number is not None:
                    period = periods_by_number.get(e.period_number)
                if not within_window(period):
                    dropped_by_window += 1
                    continue
                entries.append(
                    {
                        "entry_id": e.id,
                        "entry_kind": e.entry_kind,
                        "day_of_week": e.day_of_week,
                        "period_id": e.period_id,
                        "period_number": e.period_number,
                        "period_start": period.start_time.strftime("%H:%M") if period else None,
                        "period_end": period.end_time.strftime("%H:%M") if period else None,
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
                scope_select(select(TimetableSlot), TimetableSlot).where(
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

        # Apply date-specific overrides (substitutions, room changes).
        entry_ids = [e["entry_id"] for e in entries if isinstance(e.get("entry_id"), int)]
        override_map = {}
        if entry_ids:
            o_res = await self.session.execute(
                select(TimetableEntryOverride).where(
                    TimetableEntryOverride.entry_id.in_(entry_ids),
                    TimetableEntryOverride.date == on_date,
                    TimetableEntryOverride.status == "active",
                )
            )
            for o in o_res.scalars().all():
                override_map[o.entry_id] = o
        for e in entries:
            o = override_map.get(e["entry_id"])
            if o:
                if o.faculty_id:
                    e["faculty_id"] = o.faculty_id
                if o.room_id:
                    e["room_id"] = o.room_id
                e["override_reason"] = o.reason

        if effective.kind == "exam":
            reason = "exam_day"
        elif not entries:
            if not version:
                reason = "no_term" if not term_id else "no_version"
            elif dropped_by_window:
                reason = "filtered_window"
            elif dropped_by_kind:
                reason = "filtered_kind"
            else:
                reason = "no_entries"
        elif not version:
            reason = "legacy"

        # ETag
        import hashlib
        import json
        etag_payload = json.dumps({"v": version.id if version else None, "d": on_date.isoformat(), "n": len(entries)}, sort_keys=True)
        etag = hashlib.sha256(etag_payload.encode()).hexdigest()[:16]

        return {
            "date": on_date.isoformat(),
            "day_state": effective.day_state,
            "is_working_day": effective.is_working_day,
            "is_teaching_day": effective.is_teaching_day,
            "kind": effective.kind,
            "follows_weekday": effective.follows_weekday,
            "timetable_date": timetable_date.isoformat(),
            "timetable_weekday": timetable_date.isoweekday(),
            "term_id": term_id,
            "version_id": version.id if version else None,
            "version_no": version.version_no if version else None,
            "entries": entries,
            "reason": reason,
            "teaching_window_start": effective.teaching_window_start,
            "teaching_window_end": effective.teaching_window_end,
            "etag": etag,
        }
