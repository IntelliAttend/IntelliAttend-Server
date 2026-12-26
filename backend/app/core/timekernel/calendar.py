"""Backward-compatible calendar resolver.

The real logic lives in :class:`CalendarEngine`, which resolves every
declaration category. This adapter keeps the original ``EffectiveDay`` shape
used by attendance, alerts and exports while the consumers migrate.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.engine import CalendarEngine
from app.core.timekernel.scopes import ScopeRef
from app.models.period_grid import DEFAULT_WORKING_DAYS


@dataclass(frozen=True)
class EffectiveDay:
    date: date
    kind: str  # regular | working | restricted | holiday | exam | event | plan
    day_state: str  # working | teaching | exam | event | restricted | holiday
    is_working_day: bool
    is_teaching_day: bool
    follows_weekday: int | None
    matched_scope: ScopeRef | None
    calendar_day_id: int | None
    reason_code: str | None = None
    is_half_day: bool = False
    half_day_part: str | None = None
    teaching_window_start: int | None = None
    teaching_window_end: int | None = None

    @property
    def timetable_date(self) -> date:
        if self.follows_weekday is None:
            return self.date
        return self.date - timedelta(
            days=(self.date.isoweekday() - self.follows_weekday) % 7
        )

    @property
    def timetable_weekday(self) -> int:
        return self.timetable_date.isoweekday()


class CalendarResolver:
    def __init__(self, session: AsyncSession) -> None:
        self.engine = CalendarEngine(session)

    async def effective_day(
        self,
        tenant_id: str,
        on_date: date,
        scopes: tuple[ScopeRef, ...] = (),
        working_days: tuple[int, ...] | list[int] = DEFAULT_WORKING_DAYS,
    ) -> EffectiveDay:
        del working_days  # the engine resolves working days from time_patterns
        profile = await self.engine.resolve_day(tenant_id, on_date, scopes)
        primary = profile.primary
        return EffectiveDay(
            date=profile.date,
            kind=profile.teaching_state,
            day_state=profile.day_state,
            is_working_day=profile.is_working_day,
            is_teaching_day=profile.is_teaching_day,
            follows_weekday=profile.follows_weekday,
            matched_scope=profile.matched_scope,
            calendar_day_id=primary.id if primary else None,
            reason_code=primary.reason_code if primary else None,
            is_half_day=profile.teaching_window_start is not None
            or profile.teaching_window_end is not None,
            half_day_part=primary.half_day_part if primary else None,
            teaching_window_start=profile.teaching_window_start,
            teaching_window_end=profile.teaching_window_end,
        )
