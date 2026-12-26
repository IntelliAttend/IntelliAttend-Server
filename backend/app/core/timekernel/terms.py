"""Academic term resolution — when does the academic session run?

``academic_terms.is_current`` is deliberately **not** used: it was set once by
migration 0048 and is never refreshed, so it goes stale at rollover. The
authoritative facts are ``starts_on`` / ``ends_on`` and ``source``.

An unbounded term (NULL start or end) cannot be resolved: failing closed is
safer than guessing. Only ``confirmed`` dates are contractual;
``convention`` rows are labelled defaults awaiting school confirmation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic_term import AcademicTerm

SOURCE_PRECEDENCE = {"confirmed": 3, "observed": 2, "convention": 1}


@dataclass(frozen=True)
class TermInfo:
    id: str
    code: str
    academic_year: str
    semester: str
    term_no: int | None
    starts_on: date | None
    ends_on: date | None
    source: str
    term_scheme: str = "semester"
    status: str = "draft"

    def contains(self, day: date) -> bool:
        return (
            self.starts_on is not None
            and self.ends_on is not None
            and self.starts_on <= day <= self.ends_on
        )


def _info(row: AcademicTerm) -> TermInfo:
    return TermInfo(
        id=row.id,
        code=row.code,
        academic_year=row.academic_year,
        semester=row.semester,
        term_no=row.term_no,
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        source=row.source,
        term_scheme=getattr(row, "term_scheme", "semester"),
        status=getattr(row, "status", "draft"),
    )


class TermResolver:
    """Resolve the term that owns a date for one institution."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def current(self, tenant_id: str, on_date: date) -> TermInfo | None:
        """Most authoritative term covering ``on_date``, or None."""
        stmt = select(AcademicTerm).where(
            AcademicTerm.institution_id == tenant_id,
            AcademicTerm.starts_on.is_not(None),
            AcademicTerm.ends_on.is_not(None),
            AcademicTerm.starts_on <= on_date,
            AcademicTerm.ends_on >= on_date,
        )
        rows = (await self.session.scalars(stmt)).all()
        if not rows:
            return None
        # confirmed > observed > convention; then the term that started most
        # recently; id is a deterministic final tie-break.
        best = max(
            rows,
            key=lambda r: (
                SOURCE_PRECEDENCE.get(r.source, 0),
                r.starts_on or date.min,
                r.id,
            ),
        )
        return _info(best)

    async def by_id(self, tenant_id: str, term_id: str) -> TermInfo | None:
        """Look up a term by id, scoped to the tenant (never cross-tenant)."""
        row = await self.session.scalar(
            select(AcademicTerm).where(
                AcademicTerm.institution_id == tenant_id,
                AcademicTerm.id == term_id,
            )
        )
        return _info(row) if row else None
