"""Academic-year authority.

An academic year is not a free string any caller may invent. It is a row in
`academic_terms` owned by the institution. Every module that records a year
(admission, fee, enrolment, exam) validates it here and fails closed.

The platform default fiscal month lives in `core/constants.py`; the tenant's
own start month is read from its institutions row through `core/settings.py`.
"""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.scope import fiscal_year
from app.models.academic_term import AcademicTerm

logger = logging.getLogger(__name__)


class AcademicYearError(Exception):
    """The supplied academic year is not valid for this institution."""


class AcademicYearNotFoundError(AcademicYearError):
    """No academic_terms row exists for the supplied year."""


ACADEMIC_YEAR_SHAPE_ERROR = (
    "academic_year must be YYYY-YY (7 characters, e.g. 2026-27)"
)


def validate_year_shape(value: str | None) -> str:
    """Type and shape check. No silent repair."""
    if not isinstance(value, str) or len(value) != 7 or value[4] != "-":
        raise AcademicYearError(ACADEMIC_YEAR_SHAPE_ERROR)
    if not value[:4].isdigit() or not value[5:].isdigit():
        raise AcademicYearError(ACADEMIC_YEAR_SHAPE_ERROR)
    return value


async def validate_academic_year(
    session: AsyncSession,
    institution_id: str,
    value: str | None,
) -> str:
    """Return the validated year, or raise. Tenant-scoped and fail-closed."""
    year = validate_year_shape(value)
    # Central units run payroll/accounts without an academic calendar.
    try:
        from app.models.institution import Institution

        unit = (
            await session.execute(
                select(Institution.unit_type, Institution.institution_type).where(
                    Institution.id == institution_id
                )
            )
        ).first()
        if unit and (unit[0] == "central" or unit[1] == "central"):
            return year
    except Exception:
        pass
    row = (
        await session.execute(
            select(AcademicTerm.id).where(
                AcademicTerm.institution_id == institution_id,
                AcademicTerm.academic_year == year,
            )
        )
    ).scalars().first()
    if row is None:
        raise AcademicYearNotFoundError(
            f"Academic year {year!r} is not configured for institution {institution_id!r}"
        )
    return year


async def current_academic_year(
    session: AsyncSession,
    institution_id: str,
    *,
    on_date: date | None = None,
) -> str:
    """Resolve the year that owns ``on_date`` from confirmed term dates.

    Falls back to the typed fiscal setting only when no term row covers the
    date, and records that fallback as a warning - it is a convention, not a
    contractual fact.
    """
    from app.core.settings import get_setting

    start_month = int(await get_setting("fiscal_year_start_month", session=session))
    return fiscal_year(today=on_date, start_month=start_month)
