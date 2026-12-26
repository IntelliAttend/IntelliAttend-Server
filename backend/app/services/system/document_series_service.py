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
import re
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


class SeriesLockedError(DocumentSeriesError):
    """The series format is sealed because numbers have been issued."""


# School-facing numbers are reported to UDISE+ SDMS, whose Admission Number
# field allows at most 25 chars of [A-Za-z0-9/-]. Enforced at configure time
# so an admin can never mint a number the government upload would reject.
_SCHOOL_NUMBER_SERIES = {"application", "admission"}
_FORMAT_TOKEN_RE = re.compile(r"\{([A-Z]+)\}")
_ALLOWED_FORMAT_TOKENS = {"FY", "YYYY", "YY", "CAMPUS"}


def _expand_tokens(text: str, *, fiscal_key: str, scope_chain: str) -> str:
    """Expand {FY}/{YYYY}/{YY}/{CAMPUS} tokens in a format part."""
    campus = scope_chain.split(":", 1)[1] if scope_chain.startswith("campus:") else ""
    year4 = fiscal_key[:4] if fiscal_key[:4].isdigit() else ""
    return (
        text.replace("{FY}", fiscal_key)
        .replace("{YYYY}", year4)
        .replace("{YY}", year4[2:] if len(year4) == 4 else "")
        .replace("{CAMPUS}", campus)
    )


def render(
    prefix: str,
    value: int,
    padding: int,
    suffix: str,
    *,
    fiscal_key: str = "",
    scope_chain: str = "",
) -> str:
    return (
        f"{_expand_tokens(prefix, fiscal_key=fiscal_key, scope_chain=scope_chain)}"
        f"{str(value).zfill(padding)}"
        f"{_expand_tokens(suffix, fiscal_key=fiscal_key, scope_chain=scope_chain)}"
    )


def _validate_series_format(
    series_key: str,
    prefix: str,
    suffix: str,
    padding: int,
    *,
    fiscal_key: str,
    scope_chain: str,
    value: int,
) -> None:
    if not 1 <= padding <= 12:
        raise DocumentSeriesError("Padding must be between 1 and 12")
    for part in (prefix, suffix):
        for token in _FORMAT_TOKEN_RE.findall(part):
            if token not in _ALLOWED_FORMAT_TOKENS:
                raise DocumentSeriesError(
                    f"Unknown numbering token {{{token}}}; allowed tokens: CAMPUS, FY, YY, YYYY"
                )
    if series_key in _SCHOOL_NUMBER_SERIES:
        sample = render(
            prefix, value, padding, suffix,
            fiscal_key=fiscal_key, scope_chain=scope_chain,
        )
        if len(sample) > 25:
            raise DocumentSeriesError(
                f"Rendered number {sample!r} exceeds 25 characters "
                "(UDISE+ admission/application number limit)"
            )
        if not re.fullmatch(r"[A-Za-z0-9/-]*", sample):
            raise DocumentSeriesError(
                "School numbers may contain only letters, digits, '/' and '-' "
                "(UDISE+ admission number format)"
            )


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

        # Format sealing: once any number has been issued, the stored format
        # wins over caller-supplied defaults — issued numbers are permanent
        # register entries, so the series must never silently reformat.
        # Before first issue, caller format applies and is stored.
        if not (row.last_issued_value or 0):
            if prefix is not None:
                row.prefix = prefix
            if suffix is not None:
                row.suffix = suffix
            if padding is not None:
                row.padding = padding

        value = row.next_value
        row.next_value = value + 1
        row.last_issued_value = value
        row.last_issued_at = datetime.now(UTC)
        await session.flush()

        return {
            "value": value,
            "number": render(
                row.prefix,
                value,
                row.padding,
                row.suffix,
                fiscal_key=row.fiscal_key,
                scope_chain=row.scope_chain,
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
        return DocumentSeriesService._state_of(row)

    @staticmethod
    def _state_of(row: DocumentSeries) -> dict[str, Any]:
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
            "preview_next": render(
                row.prefix, row.next_value, row.padding, row.suffix,
                fiscal_key=row.fiscal_key, scope_chain=row.scope_chain,
            ),
            "format_locked": (row.last_issued_value or 0) > 0,
        }

    @staticmethod
    async def configure_series(
        session: AsyncSession,
        *,
        series_key: str,
        scope_chain: str = "default",
        fiscal_key: str = "",
        prefix: str | None = None,
        suffix: str | None = None,
        padding: int | None = None,
        next_value: int | None = None,
    ) -> dict[str, Any]:
        """Administer one series: format + starting number, professionally guarded.

        Rules (the numbering standard schools migrate to):
        * Format (prefix/suffix/padding) is editable only before the first
          number is issued; afterwards it is sealed — issued numbers are
          permanent register entries and stay cited on paper/TCs.
        * The starting/next number continues an existing register from the
          previous system (`next_value = last_legacy + 1`). Once issuing,
          it may only be raised, and never below last issued + 1 — numbers
          are never reused.
        * Format tokens {FY} {YYYY} {YY} {CAMPUS} expand at render time.
        * School-facing series validate against the UDISE+ field limits.
        """
        await DocumentSeriesService._ensure_in(
            session,
            series_key=series_key,
            scope_chain=scope_chain,
            fiscal_key=fiscal_key,
            prefix=prefix or "",
            suffix=suffix or "",
            padding=padding or 6,
        )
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
        if row is None:  # pragma: no cover - _ensure_in just created it
            raise SeriesNotFoundError(f"No series {series_key!r} to configure")

        issued = row.last_issued_value or 0
        locked = issued > 0
        cand_prefix = row.prefix if prefix is None else prefix
        cand_suffix = row.suffix if suffix is None else suffix
        cand_padding = row.padding if padding is None else padding
        cand_next = row.next_value if next_value is None else next_value

        _validate_series_format(
            series_key, cand_prefix, cand_suffix, cand_padding,
            fiscal_key=row.fiscal_key, scope_chain=row.scope_chain, value=cand_next,
        )

        if locked and (
            cand_prefix != row.prefix or cand_suffix != row.suffix or cand_padding != row.padding
        ):
            raise SeriesLockedError(
                "Numbering format is locked once the series has issued numbers. "
                "Set the format before first issue; the starting number can still be raised."
            )

        if next_value is not None:
            if next_value < 1:
                raise DocumentSeriesError("Next number must be at least 1")
            if next_value < issued + 1:
                raise DocumentSeriesError(
                    f"Next number cannot go below last issued + 1 ({issued + 1}); "
                    "issued numbers are never reused"
                )
            if locked and next_value < row.next_value:
                raise DocumentSeriesError(
                    "Next number can only be raised once the series has issued numbers"
                )

        row.prefix = cand_prefix
        row.suffix = cand_suffix
        row.padding = cand_padding
        row.next_value = cand_next
        await session.flush()
        return DocumentSeriesService._state_of(row)


__all__ = [
    "DocumentSeriesError",
    "DocumentSeriesService",
    "SeriesInactiveError",
    "SeriesLockedError",
    "SeriesNotFoundError",
    "render",
]
