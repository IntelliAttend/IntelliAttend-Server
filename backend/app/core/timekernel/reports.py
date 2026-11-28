"""Report context resolution — one contract for every report and export.

Reports must not compute "today", the active term or the UTC range themselves.
They ask this resolver for a signed-by-the-engine context and carry it in the
output, so two reports generated for the same tenant/date/time agree.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.clock import Clock, clock_for_timezone
from app.core.timekernel.terms import TermInfo, TermResolver
from app.models.institution import Institution


@dataclass(frozen=True)
class ReportContext:
    tenant_id: str
    timezone: str
    term: TermInfo
    local_today: date
    from_date: date
    to_date: date
    utc_from: datetime
    utc_to: datetime
    server_now: datetime
    as_of: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "timezone": self.timezone,
            "term_id": self.term.id,
            "academic_year": self.term.academic_year,
            "semester": self.term.semester,
            "term_scheme": self.term.term_scheme,
            "term_source": self.term.source,
            "local_today": self.local_today.isoformat(),
            "local_date_range": {
                "from": self.from_date.isoformat(),
                "to": self.to_date.isoformat(),
            },
            "utc_range": {
                "from": self.utc_from.isoformat(),
                "to": self.utc_to.isoformat(),
            },
            "version_ids": {
                "term_id": self.term.id,
                "term_source": self.term.source,
            },
            "server_now": self.server_now.isoformat(),
            "as_of": self.as_of.isoformat(),
        }


class ReportContextResolver:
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
        self,
        tenant_id: str,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
        as_of: datetime | None = None,
        term_id: str | None = None,
    ) -> ReportContext:
        clock = await self._clock_for(tenant_id)
        server_now = clock.now_utc()
        effective_as_of = as_of or server_now
        local_today = clock.local_date(effective_as_of)
        start = from_date or local_today
        end = to_date or start
        if end < start:
            raise ValueError("to_date must not be before from_date")

        terms = TermResolver(self.session)
        term = await terms.by_id(tenant_id, term_id) if term_id else await terms.current(tenant_id, start)
        if term is None:
            raise LookupError(f"No academic term covers {start.isoformat()} for {tenant_id}")

        return ReportContext(
            tenant_id=tenant_id,
            timezone=clock.timezone_name,
            term=term,
            local_today=local_today,
            from_date=start,
            to_date=end,
            utc_from=clock.to_utc(datetime.combine(start, time.min)),
            utc_to=clock.to_utc(datetime.combine(end + timedelta(days=1), time.min)),
            server_now=server_now,
            as_of=effective_as_of,
        )
