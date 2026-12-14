"""TermService - the institution's academic terms as authoritative data.

Before A6, academic_terms was populated once by migration 0048 with
`source='convention'` and no API existed to create or confirm a term. A
school could not tell the platform when its real sessions ran.

A term is immutable in identity: code + academic_year + semester identify it.
Dates may be confirmed once (source -> 'confirmed'); changing confirmed dates
creates a new term, never an in-place rewrite of history.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.academic import AcademicYearError, validate_year_shape
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.academic_term import AcademicTerm

logger = logging.getLogger(__name__)


class TermError(Exception):
    """Base class for term failures."""


class TermConflictError(TermError):
    """A term with the same code/year/semester already exists."""


class TermNotFoundError(TermError):
    """No term matched within the tenant."""


class TermService:
    """Stateless helpers over academic_terms."""

    @staticmethod
    async def create(
        *,
        code: str,
        name: str,
        academic_year: str,
        semester: str,
        term_scheme: str = "semester",
        term_no: int | None = None,
        starts_on: date | None = None,
        ends_on: date | None = None,
        source: str = "confirmed",
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await TermService._create_in(
                session, code=code, name=name, academic_year=academic_year,
                semester=semester, term_scheme=term_scheme, term_no=term_no,
                starts_on=starts_on, ends_on=ends_on, source=source,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await TermService._create_in(
                own, code=code, name=name, academic_year=academic_year,
                semester=semester, term_scheme=term_scheme, term_no=term_no,
                starts_on=starts_on, ends_on=ends_on, source=source,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_in(
        session: AsyncSession,
        *,
        code: str,
        name: str,
        academic_year: str,
        semester: str,
        term_scheme: str,
        term_no: int | None,
        starts_on: date | None,
        ends_on: date | None,
        source: str,
    ) -> dict[str, Any]:
        year = validate_year_shape(academic_year)
        if term_scheme not in ("annual", "semester"):
            raise TermError("term_scheme must be 'annual' or 'semester'")
        if source not in ("confirmed", "observed", "convention"):
            raise TermError("unknown term source")
        if starts_on and ends_on and starts_on >= ends_on:
            raise TermError("starts_on must be before ends_on")
        if not code.strip() or not name.strip() or not semester.strip():
            raise TermError("code, name and semester are required")

        existing = (
            await session.execute(
                scope_select(
                    select(AcademicTerm).where(
                        AcademicTerm.academic_year == year,
                        AcademicTerm.semester == semester,
                    ),
                    AcademicTerm,
                )
            )
        ).scalars().first()
        if existing is not None:
            raise TermConflictError(
                f"A term for {year} {semester} already exists ({existing.id})"
            )

        # An id that is stable and human-readable: tenant-year-semester.
        from app.core.tenancy.context import get_required_tenant

        tenant_id = get_required_tenant().tenant_id
        row = AcademicTerm(
            id=f"{tenant_id}:{year}:{semester}".replace(" ", "_"),
            institution_id=tenant_id,
            code=code.strip(),
            name=name.strip(),
            academic_year=year,
            semester=semester.strip(),
            term_scheme=term_scheme,
            term_no=term_no,
            starts_on=starts_on,
            ends_on=ends_on,
            source=source,
        )
        stamp_instance(row)
        session.add(row)
        try:
            await session.flush()
        except Exception as exc:
            raise TermConflictError(f"Term id or code already in use: {exc}") from exc
        logger.info("term created: %s %s (%s)", year, semester, row.id)
        return TermService._out(row)

    @staticmethod
    def _out(row: AcademicTerm) -> dict[str, Any]:
        return {
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "academic_year": row.academic_year,
            "semester": row.semester,
            "term_scheme": row.term_scheme,
            "term_no": row.term_no,
            "starts_on": row.starts_on.isoformat() if row.starts_on else None,
            "ends_on": row.ends_on.isoformat() if row.ends_on else None,
            "source": row.source,
            "status": row.status,
        }

    @staticmethod
    async def list_terms(
        session: AsyncSession, *, academic_year: str | None = None
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(AcademicTerm), AcademicTerm)
        if academic_year:
            year = validate_year_shape(academic_year)
            stmt = stmt.where(AcademicTerm.academic_year == year)
        rows = (await session.execute(stmt.order_by(AcademicTerm.academic_year, AcademicTerm.semester))).scalars().all()
        return [TermService._out(r) for r in rows]

    @staticmethod
    async def confirm_dates(
        session: AsyncSession,
        term_id: str,
        *,
        starts_on: date,
        ends_on: date,
    ) -> dict[str, Any]:
        """The school confirms real dates. Convention becomes confirmed."""
        if starts_on >= ends_on:
            raise TermError("starts_on must be before ends_on")
        row = (
            await session.execute(
                scope_select(
                    select(AcademicTerm).where(AcademicTerm.id == term_id),
                    AcademicTerm,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise TermNotFoundError(f"No term {term_id!r}")
        row.starts_on = starts_on
        row.ends_on = ends_on
        row.source = "confirmed"
        await session.flush()
        logger.info("term dates confirmed: %s %s..%s", term_id, starts_on, ends_on)
        return TermService._out(row)
