"""BatchService - the intake cohort of a program.

An admission batch is the stable cohort a student joins ("2023 B.Tech CSE",
"Class 5 2026"). A section belongs to a batch; an exam series declares which
batches are eligible. The batch is not derived from the year in a roll number.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.admission_batch import AdmissionBatch

logger = logging.getLogger(__name__)


class BatchError(Exception):
    """Base class for batch failures."""


class BatchConflictError(BatchError):
    """A batch with the same code/program already exists."""


class BatchService:
    """Stateless helpers over admission_batches."""

    @staticmethod
    async def create(
        *,
        code: str,
        name: str,
        admission_year: int,
        program_id: str | None = None,
        regulation_id: str | None = None,
        starts_on: date | None = None,
        ends_on: date | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await BatchService._create_in(
                session, code=code, name=name, admission_year=admission_year,
                program_id=program_id, regulation_id=regulation_id,
                starts_on=starts_on, ends_on=ends_on,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await BatchService._create_in(
                own, code=code, name=name, admission_year=admission_year,
                program_id=program_id, regulation_id=regulation_id,
                starts_on=starts_on, ends_on=ends_on,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_in(
        session: AsyncSession,
        *,
        code: str,
        name: str,
        admission_year: int,
        program_id: str | None,
        regulation_id: str | None,
        starts_on: date | None,
        ends_on: date | None,
    ) -> dict[str, Any]:
        if not 1900 <= admission_year <= 2200:
            raise BatchError("admission_year must be between 1900 and 2200")
        if starts_on and ends_on and starts_on >= ends_on:
            raise BatchError("starts_on must be before ends_on")
        if not code.strip() or not name.strip():
            raise BatchError("code and name are required")

        existing = (
            await session.execute(
                scope_select(
                    select(AdmissionBatch).where(
                        AdmissionBatch.code == code.strip(),
                        AdmissionBatch.program_id == program_id,
                    ),
                    AdmissionBatch,
                )
            )
        ).scalars().first()
        if existing is not None:
            raise BatchConflictError(f"Batch {code!r} already exists for this program")

        row = AdmissionBatch(
            code=code.strip(), name=name.strip(), admission_year=admission_year,
            program_id=program_id, regulation_id=regulation_id,
            starts_on=starts_on, ends_on=ends_on, is_active=True, source="configured",
        )
        stamp_instance(row)
        session.add(row)
        try:
            await session.flush()
        except Exception as exc:
            raise BatchConflictError(f"Batch code already in use: {exc}") from exc
        logger.info("admission batch created: %s (%s)", code, row.id)
        return BatchService._out(row)

    @staticmethod
    def _out(row: AdmissionBatch) -> dict[str, Any]:
        return {
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "admission_year": row.admission_year,
            "program_id": row.program_id,
            "regulation_id": row.regulation_id,
            "starts_on": row.starts_on.isoformat() if row.starts_on else None,
            "ends_on": row.ends_on.isoformat() if row.ends_on else None,
            "is_active": row.is_active,
            "source": row.source,
        }

    @staticmethod
    async def list_batches(
        session: AsyncSession, *, admission_year: int | None = None
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(AdmissionBatch), AdmissionBatch)
        if admission_year:
            stmt = stmt.where(AdmissionBatch.admission_year == admission_year)
        rows = (await session.execute(stmt.order_by(AdmissionBatch.admission_year.desc(), AdmissionBatch.code))).scalars().all()
        return [BatchService._out(r) for r in rows]
