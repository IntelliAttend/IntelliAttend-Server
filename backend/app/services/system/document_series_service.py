"""Document numbering service.

Allocates the numbers a school puts on paper: admission number, application
number, fee receipt number, invoice number, certificate number, transfer
certificate number, exam seat number.

Contract
--------
* **Gapless.** A number is consumed only when the caller's transaction
  commits. Allocation takes a row lock, so two concurrent issuers never take
  the same value.
* **Scoped.** The chain is ``institution -> scope -> fiscal key``. A campus
  may run its own series; a new fiscal key restarts the counter.
* **Auditable.** ``last_issued_value`` is the watermark. A gap between the
  watermark and the highest issued number is provable, not arguable.

Usage
-----
    number = await DocumentSeriesService.next_number(
        series_key="admission",
        scope_chain="campus:1",
        fiscal_key="2026-27",
        prefix="ADM",
    )
    # -> "ADM2026-27000042"

The returned value is the rendered string. Use ``allocate`` when the caller
wants the raw integer as well.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.document_series import DocumentSeries

logger = logging.getLogger(__name__)


class DocumentSeriesError(Exception):
    """Base class for numbering failures."""


class SeriesNotFoundError(DocumentSeriesError):
    """No series row matched the requested scope."""


class SeriesInactiveError(DocumentSeriesError):
    """The series exists but is switched off."""


def render(prefix: str, value: int, padding: int, suffix: str) -> str:
    return f"{prefix}{str(value).zfill(padding)}{suffix}"


class DocumentSeriesService:
    """Stateless helpers over the document_series table."""

    @staticmethod
    async def ensure_series(
        *,
        series_key: str,
        scope_chain: str = "default",
        fiscal_key: str = "",
        prefix: str = "",
        suffix: str = "",
        padding: int = 6,
        session: AsyncSession | None = None,
    ) -> DocumentSeries:
        """Create the series row if it does not exist. Idempotent."""
        if session is not None:
            return await DocumentSeriesService._ensure_in(
                session,
                series_key=series_key,
                scope_chain=scope_chain,
                fiscal_key=fiscal_key,
                prefix=prefix,
                suffix=suffix,
                padding=padding,
            )

        factory = get_session_factory()
        async with factory() as own:
            row = await DocumentSeriesService._ensure_in(
                own,
                series_key=series_key,
                scope_chain=scope_chain,
                fiscal_key=fiscal_key,
                prefix=prefix,
                suffix=suffix,
                padding=padding,
            )
            await own.commit()
            await own.refresh(row)
            return row

    @staticmethod
    async def _ensure_in(
        session: AsyncSession,
        *,
        series_key: str,
        scope_chain: str,
        fiscal_key: str,
        prefix: str,
        suffix: str,
        padding: int,
    ) -> DocumentSeries:
        stmt = scope_select(
            select(DocumentSeries).where(
                DocumentSeries.series_key == series_key,
                DocumentSeries.scope_chain == scope_chain,
                DocumentSeries.fiscal_key == fiscal_key,
            ),
            DocumentSeries,
        )
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is not None:
            return row

        row = DocumentSeries(
            series_key=series_key,
            scope_chain=scope_chain,
            fiscal_key=fiscal_key,
            prefix=prefix,
            suffix=suffix,
            padding=padding,
            next_value=1,
        )
        stamp_instance(row)
        session.add(row)
        await session.flush()
        return row

    @staticmethod
    async def allocate(
        *,
        series_key: str,
        scope_chain: str = "default",
        fiscal_key: str = "",
        prefix: str | None = None,
        suffix: str | None = None,
        padding: int | None = None,
        auto_ensure: bool = True,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Take the next value from the series.

        The row is locked for the rest of the transaction, so the value is
        safe even under concurrent issuers. The number is only really spent
        when the caller's transaction commits.

        With ``auto_ensure`` (the default) a missing series is created rather
        than refused: the first enquiry of a new school should not fail
        because nobody set up a numbering series first. Pass
        ``auto_ensure=False`` to make a missing series an error.
        """
        if session is not None:
            if auto_ensure:
                await DocumentSeriesService._ensure_in(
                    session,
                    series_key=series_key,
                    scope_chain=scope_chain,
                    fiscal_key=fiscal_key,
                    prefix=prefix or "",
                    suffix=suffix or "",
                    padding=padding or 6,
                )
            return await DocumentSeriesService._allocate_in(
                session,
                series_key=series_key,
                scope_chain=scope_chain,
                fiscal_key=fiscal_key,
                prefix=prefix,
                suffix=suffix,
                padding=padding,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await DocumentSeriesService._allocate_in(
                own,
                series_key=series_key,
                scope_chain=scope_chain,
                fiscal_key=fiscal_key,
                prefix=prefix,
                suffix=suffix,
                padding=padding,
            )
            await own.commit()
            return result

    @staticmethod
    async def _allocate_in(
        session: AsyncSession,
        *,
        series_key: str,
        scope_chain: str,
        fiscal_key: str,
        prefix: str | None,
        suffix: str | None,
        padding: int | None,
    ) -> dict[str, Any]:
        stmt = (
            scope_select(
                select(DocumentSeries).where(
                    DocumentSeries.series_key == series_key,
                    DocumentSeries.scope_chain == scope_chain,
                    DocumentSeries.fiscal_key == fiscal_key,
                ),
                DocumentSeries,
            )
            .with_for_update()
        )
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise SeriesNotFoundError(
                f"No series {series_key!r} for scope {scope_chain!r} "
                f"and fiscal key {fiscal_key!r}. Call ensure_series() first."
            )
        if not row.is_active:
            raise SeriesInactiveError(f"Series {series_key!r} is inactive.")

        value = row.next_value
        row.next_value = value + 1
        row.last_issued_value = value
        row.last_issued_at = datetime.now(UTC)
        await session.flush()

        return {
            "value": value,
            "number": render(
                prefix if prefix is not None else row.prefix,
                value,
                padding if padding is not None else row.padding,
                suffix if suffix is not None else row.suffix,
            ),
            "series_key": row.series_key,
            "scope_chain": row.scope_chain,
            "fiscal_key": row.fiscal_key,
        }

    @staticmethod
    async def next_number(
        *,
        series_key: str,
        scope_chain: str = "default",
        fiscal_key: str = "",
        prefix: str | None = None,
        suffix: str | None = None,
        padding: int | None = None,
        auto_ensure: bool = True,
        session: AsyncSession | None = None,
    ) -> str:
        """Convenience wrapper returning only the rendered number."""
        result = await DocumentSeriesService.allocate(
            series_key=series_key,
            scope_chain=scope_chain,
            fiscal_key=fiscal_key,
            prefix=prefix,
            suffix=suffix,
            padding=padding,
            auto_ensure=auto_ensure,
            session=session,
        )
        return result["number"]

    @staticmethod
    async def current_state(
        session: AsyncSession, series_key: str, scope_chain: str = "default", fiscal_key: str = ""
    ) -> dict[str, Any] | None:
        """Read the counter without consuming a value (admin view)."""
        stmt = scope_select(
            select(DocumentSeries).where(
                DocumentSeries.series_key == series_key,
                DocumentSeries.scope_chain == scope_chain,
                DocumentSeries.fiscal_key == fiscal_key,
            ),
            DocumentSeries,
        )
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return None
        return {
            "series_key": row.series_key,
            "scope_chain": row.scope_chain,
            "fiscal_key": row.fiscal_key,
            "prefix": row.prefix,
            "suffix": row.suffix,
            "padding": row.padding,
            "next_value": row.next_value,
            "last_issued_value": row.last_issued_value,
            "last_issued_at": row.last_issued_at,
            "is_active": row.is_active,
        }


__all__ = [
    "DocumentSeriesError",
    "DocumentSeriesService",
    "SeriesInactiveError",
    "SeriesNotFoundError",
    "render",
]
