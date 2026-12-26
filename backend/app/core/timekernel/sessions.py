"""Is this class live right now? One fail-closed decision for every caller.

A session is valid only when all of these hold:

1. its term covers the tenant-local date
2. the calendar says it is a teaching day (including weekly off-days from
   the time pattern and ``follows_day`` substitution)
3. the slot's weekday matches the *effective* timetable weekday
4. local wall time is inside ``[start - grace, end + grace]``

Unlike the current ``_is_slot_current``, an error or a missing value denies.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.calendar import CalendarResolver, EffectiveDay
from app.core.timekernel.clock import Clock, time_to_minutes
from app.core.timekernel.patterns import TimePatternResolver
from app.core.timekernel.policy import SessionPolicy
from app.core.timekernel.scopes import ScopeRef
from app.core.timekernel.terms import TermInfo, TermResolver
from app.models.enrollment import TimetableSlot


@dataclass(frozen=True)
class SlotRef:
    """The timetable facts a session window decision needs."""

    day_of_week: int | None = None  # ISO 1=Mon..7=Sun
    start_time: object = None
    end_time: object = None
    term_id: str | None = None
    slot_id: str | int | None = None


@dataclass(frozen=True)
class WindowDecision:
    allowed: bool
    reason: str  # ok | no_term | term_closed | not_teaching_day | wrong_day
    #           | no_slot_times | outside_window | outside_half_day | no_slot
    local_date: date
    timetable_weekday: int
    local_minutes: int
    term: TermInfo | None = None
    day: EffectiveDay | None = None


class SessionWindowResolver:
    def __init__(
        self,
        session: AsyncSession,
        clock: Clock,
        policy: SessionPolicy | None = None,
    ) -> None:
        self.session = session
        self.clock = clock
        self.policy = policy or SessionPolicy()
        self.terms = TermResolver(session)
        self.patterns = TimePatternResolver(session)
        self.calendar = CalendarResolver(session)

    async def evaluate(
        self,
        tenant_id: str,
        slot: SlotRef,
        at_utc: datetime | None = None,
        scopes: tuple[ScopeRef, ...] = (),
    ) -> WindowDecision:
        now = self.clock.now_utc() if at_utc is None else at_utc
        local = self.clock.to_local(now)
        day_date = local.date()
        minutes = local.hour * 60 + local.minute

        term: TermInfo | None
        if slot.term_id:
            term = await self.terms.by_id(tenant_id, slot.term_id)
            if term is None or not term.contains(day_date):
                return WindowDecision(False, "term_closed", day_date, 0, minutes, term)
        else:
            term = await self.terms.current(tenant_id, day_date)
            if term is None:
                return WindowDecision(False, "no_term", day_date, 0, minutes)

        # Lifecycle gate: only an active term may accept new attendance windows.
        # `closing`/`archived` still allow historical reads and fee settlement.
        if term is not None and term.status != "active":
            return WindowDecision(False, "term_closed", day_date, 0, minutes, term)

        pattern = await self.patterns.pattern_for(tenant_id, day_date, scopes)
        eff_day = await self.calendar.effective_day(
            tenant_id, day_date, scopes, pattern.working_days
        )
        weekday = eff_day.timetable_weekday

        if not eff_day.is_teaching_day:
            return WindowDecision(
                False, "not_teaching_day", day_date, weekday, minutes, term, eff_day
            )
        # A half-day holiday keeps classes only on one side of its boundary.
        if eff_day.teaching_window_start is not None or eff_day.teaching_window_end is not None:
            half_start = eff_day.teaching_window_start or 0
            half_end = eff_day.teaching_window_end or 24 * 60
            if not (half_start <= minutes <= half_end):
                return WindowDecision(
                    False, "outside_half_day", day_date, weekday, minutes, term, eff_day
                )
        if slot.day_of_week is not None and int(slot.day_of_week) != weekday:
            return WindowDecision(False, "wrong_day", day_date, weekday, minutes, term, eff_day)

        start = time_to_minutes(slot.start_time)
        end = time_to_minutes(slot.end_time)
        if start is None or end is None or start >= end:
            return WindowDecision(False, "no_slot_times", day_date, weekday, minutes, term, eff_day)

        # Strict half-open selection: ``start <= t < end`` (grace widens only
        # the submission window, never the "which period is running" answer).
        window_start = start - self.policy.start_grace_minutes
        window_end = end + self.policy.end_grace_minutes
        if not (window_start <= minutes < window_end):
            return WindowDecision(
                False, "outside_window", day_date, weekday, minutes, term, eff_day
            )

        return WindowDecision(True, "ok", day_date, weekday, minutes, term, eff_day)

    async def resolve_slot(
        self,
        tenant_id: str,
        slot_id: str | int,
        at_utc: datetime | None = None,
        scopes: tuple[ScopeRef, ...] = (),
    ) -> WindowDecision:
        """Resolve a stored slot for this tenant and evaluate its window.

        A missing row, a malformed id or a slot owned by another tenant is a
        denial. There is deliberately no path that guesses a slot's times.
        """
        now = self.clock.now_utc() if at_utc is None else at_utc
        local = self.clock.to_local(now)
        try:
            sid = int(slot_id)
        except (TypeError, ValueError):
            sid = None
        if sid is None:
            return WindowDecision(
                False, "no_slot", local.date(), 0, local.hour * 60 + local.minute
            )
        row = await self.session.scalar(
            select(TimetableSlot).where(
                TimetableSlot.id == sid,
                TimetableSlot.institution_id == tenant_id,
            )
        )
        if row is None:
            return WindowDecision(
                False, "no_slot", local.date(), 0, local.hour * 60 + local.minute
            )
        return await self.evaluate(
            tenant_id,
            SlotRef(
                day_of_week=row.day_of_week,
                start_time=row.start_time,
                end_time=row.end_time,
                slot_id=row.id,
            ),
            at_utc=now,
            scopes=scopes,
        )

    async def is_class_live(
        self,
        tenant_id: str,
        slot: SlotRef,
        at_utc: datetime | None = None,
        scopes: tuple[ScopeRef, ...] = (),
    ) -> bool:
        return (await self.evaluate(tenant_id, slot, at_utc, scopes)).allowed

    async def is_slot_live(
        self,
        tenant_id: str,
        slot_id: str | int,
        at_utc: datetime | None = None,
        scopes: tuple[ScopeRef, ...] = (),
    ) -> bool:
        """Boolean form of :meth:`resolve_slot` for attendance window checks."""
        return (await self.resolve_slot(tenant_id, slot_id, at_utc, scopes)).allowed
