"""Calendar engine — the authoritative answer to "what is this day?".

Every category (holiday, working, exam, academic plan, event) is a typed
declaration. The engine resolves them for a date and scope chain and returns a
single :class:`DayProfile`: one teaching state plus all declarations that apply.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.patterns import TimePatternResolver
from app.core.timekernel.registry import (
    CATEGORIES,
    IMPACT_PRECEDENCE,
    TeachingImpact,
)
from app.core.timekernel.scopes import ScopeRef, scope_chain
from app.models.calendar_declaration import CalendarDeclaration
from app.models.period_grid import DEFAULT_WORKING_DAYS


@dataclass(frozen=True)
class DeclarationInfo:
    id: int
    category_code: str
    name: str
    starts_on: date
    ends_on: date | None
    scope_type: str
    scope_id: str | None
    impact: TeachingImpact
    payload: dict
    reason_code: str | None
    version_no: int
    is_half_day: bool
    half_day_part: str | None


@dataclass(frozen=True)
class DayProfile:
    date: date
    teaching_state: str  # regular | working | restricted | holiday | exam | event | plan
    day_state: str  # working | teaching | exam | event | restricted | holiday
    is_working_day: bool
    is_teaching_day: bool
    follows_weekday: int | None
    timetable_date: date
    timetable_weekday: int
    teaching_window_start: int | None
    teaching_window_end: int | None
    declarations: tuple[DeclarationInfo, ...]
    primary: DeclarationInfo | None
    matched_scope: ScopeRef | None
    working_days: tuple[int, ...]
    grid_id: str | None


class CalendarEngine:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.patterns = TimePatternResolver(session)

    async def resolve_day(
        self,
        tenant_id: str,
        on_date: date,
        scopes: tuple[ScopeRef, ...] = (),
    ) -> DayProfile:
        pattern = await self.patterns.pattern_for(tenant_id, on_date, scopes)
        working_days = pattern.working_days

        rows = (
            await self.session.scalars(
                select(CalendarDeclaration).where(
                    CalendarDeclaration.institution_id == tenant_id,
                    CalendarDeclaration.status == "published",
                    CalendarDeclaration.starts_on <= on_date,
                    func.coalesce(CalendarDeclaration.ends_on, CalendarDeclaration.starts_on)
                    >= on_date,
                )
            )
        ).all()

        matched_rows: list[CalendarDeclaration] = []
        matched_scope: ScopeRef | None = None
        for scope in scope_chain(scopes):
            candidates = [
                r
                for r in rows
                if r.scope_type == scope.scope_type and r.scope_id == scope.scope_id
            ]
            if candidates:
                matched_rows = candidates
                matched_scope = scope
                break

        infos = tuple(
            DeclarationInfo(
                id=r.id,
                category_code=r.category_code,
                name=r.name,
                starts_on=r.starts_on,
                ends_on=r.ends_on,
                scope_type=r.scope_type,
                scope_id=r.scope_id,
                impact=CATEGORIES[r.category_code].impact,
                payload=r.payload or {},
                reason_code=r.reason_code,
                version_no=r.version_no,
                is_half_day=bool(r.is_half_day),
                half_day_part=r.half_day_part,
            )
            for r in matched_rows
        )

        primary_info: DeclarationInfo | None = None
        primary_row: CalendarDeclaration | None = None
        if matched_rows:

            def priority(row: CalendarDeclaration) -> tuple[int, int, int]:
                info = CATEGORIES[row.category_code]
                return (
                    IMPACT_PRECEDENCE[info.impact],
                    row.version_no,
                    row.id,
                )

            primary_row = max(matched_rows, key=priority)
            primary_info = next(i for i in infos if i.id == primary_row.id)

        follows = primary_row.follows_day if primary_row else None
        timetable_date = (
            on_date
            if follows is None
            else on_date - timedelta(days=(on_date.isoweekday() - follows) % 7)
        )
        weekday = timetable_date.isoweekday()

        window_start: int | None = None
        window_end: int | None = None
        regular_teaching = weekday in set(working_days)

        if primary_info is None:
            state = "regular"
            teaching = regular_teaching
        else:
            impact = primary_info.impact
            if impact is TeachingImpact.RESTORE:
                state, teaching = "working", True
            elif impact is TeachingImpact.INFORMATIONAL:
                state, teaching = "plan", regular_teaching
            elif impact is TeachingImpact.RESTRICT or (
                primary_row is not None and primary_row.is_half_day
            ):
                state, teaching = "restricted", True
                boundary = None
                if primary_row and primary_row.half_day_boundary_time:
                    boundary = (
                        primary_row.half_day_boundary_time.hour * 60
                        + primary_row.half_day_boundary_time.minute
                    )
                boundary = boundary if boundary is not None else 13 * 60
                if primary_row and primary_row.half_day_part == "first":
                    window_start, window_end = boundary, 24 * 60
                else:
                    window_start, window_end = 0, boundary
            elif primary_info.category_code == "exam":
                state, teaching = "exam", False
            elif primary_row is not None and primary_row.follows_day is not None:
                # "Tuesday follows Monday" — a holiday label with a
                # substitution rule is a teaching day on the referenced grid.
                state = primary_info.category_code
                teaching = True
            else:
                state = primary_info.category_code
                teaching = False

        is_working = state not in {"holiday"}
        return DayProfile(
            date=on_date,
            teaching_state=state,
            day_state=state,
            is_working_day=is_working,
            is_teaching_day=teaching,
            follows_weekday=follows,
            timetable_date=timetable_date,
            timetable_weekday=weekday,
            teaching_window_start=window_start,
            teaching_window_end=window_end,
            declarations=infos,
            primary=primary_info,
            matched_scope=matched_scope,
            working_days=working_days,
            grid_id=pattern.grid_id,
        )
