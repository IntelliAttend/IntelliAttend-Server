"""Working week and period-grid resolution.

``time_patterns`` rows are scoped and carry a JSON list of ISO weekdays plus
the default grid for that scope. ``period_grids`` / ``periods`` are the new
authoritative grid; the legacy ``slot_definitions`` remains a compatibility
mirror during the cutover.

``validate_working_days`` is finally called here — a typo'd working week must
raise, not silently cancel classes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.scopes import ScopeRef, scope_chain
from app.models.period_grid import DEFAULT_WORKING_DAYS, TimePattern, validate_working_days


@dataclass(frozen=True)
class PatternInfo:
    working_days: tuple[int, ...]
    grid_id: str | None
    source: str
    matched_scope: ScopeRef | None


class TimePatternResolver:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def pattern_for(
        self,
        tenant_id: str,
        on_date: date,
        scopes: tuple[ScopeRef, ...] = (),
    ) -> PatternInfo:
        """Most specific pattern for a tenant/date/scope chain.

        ``on_date`` is accepted for API symmetry; patterns have no effective
        date range yet (see TODO §D), so selection is scope-only today.
        """
        del on_date  # no effective range on time_patterns yet
        rows = (
            await self.session.scalars(
                select(TimePattern).where(TimePattern.institution_id == tenant_id)
            )
        ).all()

        for scope in scope_chain(scopes):
            candidates = [
                r
                for r in rows
                if r.scope_type == scope.scope_type and r.scope_id == scope.scope_id
            ]
            if candidates:
                row = max(candidates, key=lambda r: r.id)
                days = tuple(validate_working_days(list(row.working_days or [])))
                return PatternInfo(
                    working_days=days,
                    grid_id=row.default_grid_id,
                    source=row.source,
                    matched_scope=scope,
                )

        # No explicit time_pattern row: fall back to the tenant-owned
        # working_days setting, resolved along the same scope chain, so a
        # campus/program override saved in settings actually drives the calendar.
        from app.core.settings import resolve_setting
        from app.core.tenancy.errors import TenantContextMissingError

        chain = [(s.scope_type, s.scope_id) for s in scope_chain(scopes)]
        try:
            saved = await resolve_setting(
                self.session, "working_days", institution_id=tenant_id, scope_chain=chain
            )
        except (TenantContextMissingError, SQLAlchemyError):
            # Internal callers (cache hydration, exports, SQLite mirrors) may
            # have neither a request context nor the settings table; keep the
            # historical default there rather than failing the calendar.
            saved = None
        day_no = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7}
        days = tuple(sorted({day_no[str(d).lower()] for d in (saved or []) if str(d).lower() in day_no}))
        return PatternInfo(
            working_days=days or tuple(DEFAULT_WORKING_DAYS),
            grid_id=None,
            source="convention",
            matched_scope=None,
        )
