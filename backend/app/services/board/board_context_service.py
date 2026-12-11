"""Server-resolved SmartBoard context — the board renders, never computes."""

from __future__ import annotations

import hashlib
import json
from datetime import time as dt_time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.clock import Clock, clock_for_timezone, server_time_payload
from app.core.timekernel.engine import CalendarEngine, DayProfile
from app.core.timekernel.patterns import TimePatternResolver
from app.core.timekernel.terms import TermResolver
from app.models.institution import Institution
from app.models.period_grid import Period, PeriodGrid
from app.services.academic.exam_session_service import ExamSessionService


class BoardContextError(LookupError):
    """The board has no trustworthy context and must fail closed."""


def _serialize_day(profile: DayProfile) -> dict[str, Any]:
    return {
        "date": profile.date.isoformat(),
        "state": profile.teaching_state,
        "day_state": profile.day_state,
        "is_working_day": profile.is_working_day,
        "is_teaching_day": profile.is_teaching_day,
        "follows_weekday": profile.follows_weekday,
        "timetable_date": profile.timetable_date.isoformat(),
        "teaching_window_start": profile.teaching_window_start,
        "teaching_window_end": profile.teaching_window_end,
        "declarations": [
            {
                "category": d.category_code,
                "name": d.name,
                "version": d.version_no,
            }
            for d in profile.declarations
        ],
    }


class BoardContextService:
    def __init__(self, session: AsyncSession, clock: Clock | None = None) -> None:
        self.session = session
        self._clock = clock

    async def _clock_for(self, tenant_id: str) -> Clock:
        if self._clock is not None:
            return self._clock
        timezone_name = await self.session.scalar(
            select(Institution.timezone).where(Institution.id == tenant_id)
        )
        return clock_for_timezone(timezone_name)

    async def resolve(
        self, tenant_id: str, board_id: str, room_id: str | None
    ) -> dict[str, Any]:
        clock = await self._clock_for(tenant_id)
        local_now = clock.now_local()
        day = local_now.date()
        minutes = local_now.hour * 60 + local_now.minute
        at_time = dt_time(local_now.hour, local_now.minute, 0)

        day_profile = await CalendarEngine(self.session).resolve_day(tenant_id, day)
        pattern = await TimePatternResolver(self.session).pattern_for(tenant_id, day)
        periods: list[Period] = []
        if pattern.grid_id:
            periods = list(
                (
                    await self.session.scalars(
                        select(Period)
                        .join(PeriodGrid, Period.grid_id == PeriodGrid.id)
                        .where(
                            Period.grid_id == pattern.grid_id,
                            PeriodGrid.institution_id == tenant_id,
                        )
                        .order_by(Period.start_time, Period.id)
                    )
                ).all()
            )

        def period_view(period: Period | None, remaining: bool = False) -> dict[str, Any] | None:
            if period is None:
                return None
            end = period.end_time.hour * 60 + period.end_time.minute
            view: dict[str, Any] = {
                "number": period.period_number,
                "label": period.label,
                "kind": period.kind,
                "start": period.start_time.strftime("%H:%M"),
                "end": period.end_time.strftime("%H:%M"),
            }
            if remaining:
                view["remaining_seconds"] = max(0, (end - minutes) * 60)
            return view

        # Strict half-open [start, end): at 10:00:00 the 09:00-10:00 period is
        # already over and the 10:00-11:00 period is the only match. The query
        # orders by (start_time, id), so ties resolve deterministically.
        current_period = next(
            (
                p
                for p in periods
                if p.start_time.hour * 60 + p.start_time.minute
                <= minutes
                < p.end_time.hour * 60 + p.end_time.minute
            ),
            None,
        )
        next_period = next(
            (p for p in periods if p.start_time.hour * 60 + p.start_time.minute > minutes),
            None,
        )

        exam_sessions: list[dict[str, Any]] = []
        if room_id:
            exam_sessions = await ExamSessionService(self.session).resolve_for_board(
                tenant_id, room_id, day, at_time
            )

        timetable_context = None
        # Look up board profile for section_id
        from app.models.board_profile import BoardProfile

        bp = await self.session.scalar(
            select(BoardProfile).where(BoardProfile.user_id == board_id, BoardProfile.institution_id == tenant_id)
        )
        if bp and getattr(bp, "section_id", None):
            from app.modules.timetable.day_schedule_resolver import DayScheduleResolver

            timetable_context = await DayScheduleResolver(self.session).resolve(
                tenant_id, bp.section_id, day
            )

        term = await TermResolver(self.session).current(tenant_id, day)
        payload: dict[str, Any] = {
            "tenant_id": tenant_id,
            "board": {"id": board_id, "room_id": room_id},
            "day": _serialize_day(day_profile),
            "now": {
                "period": period_view(current_period, remaining=True),
                "next": period_view(next_period),
                "local_time": local_now.isoformat(),
            },
            "active_exam": exam_sessions[0] if exam_sessions else None,
            "timetable": timetable_context,
            "timetable_reason": (
                "no_section"
                if timetable_context is None
                else timetable_context.get("reason", "ok")
            ),
            "term_id": term.id if term else None,
            "schedule_version": day_profile.primary.version_no if day_profile.primary else 1,
            "server": server_time_payload(clock),
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()[:16]
        payload["etag"] = digest
        return payload
