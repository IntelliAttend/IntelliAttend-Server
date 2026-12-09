"""Exam series administration — the versioned authority for an exam cycle.

An exam series binds term, regulation, program, eligible admission batches, fee
windows and result release to one published identity. Changes supersede the old
version instead of rewriting published facts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.registry import CATEGORIES
from app.models.academic_term import AcademicTerm
from app.models.admission_batch import AdmissionBatch
from app.models.authority_document import AuthorityDocument
from app.models.department import Program
from app.models.exam_series import (
    EXAM_SERIES_KINDS,
    EXAM_SERIES_STATUSES,
    ExamSeries,
)
from app.models.syllabus import Regulation

SESSION_WINDOWS = ("FN", "AN", "EVENING")


class ExamSeriesError(ValueError):
    """Invalid exam series data."""


@dataclass(frozen=True)
class ExamSeriesInput:
    code: str
    name: str
    term_id: str
    starts_on: date
    ends_on: date
    exam_kind: str = "regular"
    regulation_id: str | None = None
    program_id: str | None = None
    eligible_batches: list[int] | None = None
    session_windows: list[str] | None = None
    fee_start_on: date | None = None
    fee_end_on: date | None = None
    fee_late_slabs: list[dict[str, Any]] | None = None
    hall_ticket_rule: dict[str, Any] | None = None
    result_release_at: datetime | None = None
    result_release_note: str | None = None
    status: str = "draft"
    source_notice_ref: str | None = None
    source_document_id: int | None = None
    effective_from: date | None = None
    effective_to: date | None = None

    def validate(self) -> None:
        if not self.code or not self.code.strip():
            raise ExamSeriesError("code must not be empty")
        if not self.name or not self.name.strip():
            raise ExamSeriesError("name must not be empty")
        if not self.term_id:
            raise ExamSeriesError("term_id is required")
        if self.exam_kind not in EXAM_SERIES_KINDS:
            raise ExamSeriesError(f"exam_kind must be one of {sorted(EXAM_SERIES_KINDS)}")
        if self.status not in EXAM_SERIES_STATUSES:
            raise ExamSeriesError(f"status must be one of {sorted(EXAM_SERIES_STATUSES)}")
        if self.ends_on < self.starts_on:
            raise ExamSeriesError("ends_on must not be before starts_on")
        windows = list(self.session_windows or [])
        if not windows or any(w not in SESSION_WINDOWS for w in windows):
            raise ExamSeriesError(f"session_windows must use {SESSION_WINDOWS}")
        if len(set(windows)) != len(windows):
            raise ExamSeriesError("session_windows must not contain duplicates")
        batches = list(self.eligible_batches or [])
        if any(not isinstance(b, int) or isinstance(b, bool) for b in batches):
            raise ExamSeriesError("eligible_batches must be integer batch IDs")
        if len(set(batches)) != len(batches):
            raise ExamSeriesError("eligible_batches must not contain duplicates")
        if self.fee_start_on and self.fee_end_on and self.fee_end_on < self.fee_start_on:
            raise ExamSeriesError("fee_end_on must not be before fee_start_on")
        if self.effective_to and self.effective_from and self.effective_to < self.effective_from:
            raise ExamSeriesError("effective_to must not be before effective_from")


def assert_exam_series_authority(ctx: Any) -> None:
    """Exam series use the same authority as exam calendar items."""
    role = (getattr(ctx, "role", "") or "").lower()
    allowed = CATEGORIES["exam"].authority_roles
    if role not in allowed:
        raise PermissionError(f"Role {role!r} may not manage exam series")


class ExamSeriesService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def serialize(row: ExamSeries) -> dict[str, Any]:
        return {
            "id": row.id,
            "institution_id": row.institution_id,
            "term_id": row.term_id,
            "regulation_id": row.regulation_id,
            "program_id": row.program_id,
            "code": row.code,
            "name": row.name,
            "exam_kind": row.exam_kind,
            "eligible_batches": list(row.eligible_batches or []),
            "session_windows": list(row.session_windows or []),
            "starts_on": row.starts_on.isoformat(),
            "ends_on": row.ends_on.isoformat(),
            "fee_start_on": row.fee_start_on.isoformat() if row.fee_start_on else None,
            "fee_end_on": row.fee_end_on.isoformat() if row.fee_end_on else None,
            "fee_late_slabs": list(row.fee_late_slabs or []),
            "hall_ticket_rule": dict(row.hall_ticket_rule or {}),
            "result_release_at": (
                row.result_release_at.isoformat() if row.result_release_at else None
            ),
            "result_release_note": row.result_release_note,
            "status": row.status,
            "version_no": row.version_no,
            "source_notice_ref": row.source_notice_ref,
            "source_document_id": row.source_document_id,
            "effective_from": row.effective_from.isoformat() if row.effective_from else None,
            "effective_to": row.effective_to.isoformat() if row.effective_to else None,
            "created_by": row.created_by,
        }

    async def _validate_relations(self, tenant_id: str, data: ExamSeriesInput) -> None:
        term = await self.session.scalar(
            select(AcademicTerm.id).where(
                AcademicTerm.id == data.term_id, AcademicTerm.institution_id == tenant_id
            )
        )
        if term is None:
            raise ExamSeriesError("term_id does not belong to this institution")
        if data.regulation_id:
            regulation = await self.session.scalar(
                select(Regulation.id).where(
                    Regulation.id == data.regulation_id,
                    Regulation.institution_id == tenant_id,
                )
            )
            if regulation is None:
                raise ExamSeriesError("regulation_id does not belong to this institution")
        if data.program_id:
            program = await self.session.scalar(
                select(Program.id).where(
                    Program.id == data.program_id, Program.institution_id == tenant_id
                )
            )
            if program is None:
                raise ExamSeriesError("program_id does not belong to this institution")
        if data.source_document_id is not None:
            document = await self.session.scalar(
                select(AuthorityDocument.id).where(
                    AuthorityDocument.id == data.source_document_id,
                    AuthorityDocument.institution_id == tenant_id,
                )
            )
            if document is None:
                raise ExamSeriesError("source_document_id does not belong to this institution")
        batch_ids = list(data.eligible_batches or [])
        if batch_ids:
            found = set(
                (
                    await self.session.scalars(
                        select(AdmissionBatch.id).where(
                            AdmissionBatch.institution_id == tenant_id,
                            AdmissionBatch.id.in_(batch_ids),
                        )
                    )
                ).all()
            )
            missing = sorted(set(batch_ids) - found)
            if missing:
                raise ExamSeriesError(f"unknown admission batch IDs: {missing}")

    def _apply(self, row: ExamSeries, data: ExamSeriesInput, created_by: str) -> None:
        row.term_id = data.term_id
        row.regulation_id = data.regulation_id
        row.program_id = data.program_id
        row.code = data.code.strip()
        row.name = data.name.strip()
        row.exam_kind = data.exam_kind
        row.eligible_batches = list(data.eligible_batches or [])
        row.session_windows = list(data.session_windows or ["FN", "AN"])
        row.starts_on = data.starts_on
        row.ends_on = data.ends_on
        row.fee_start_on = data.fee_start_on
        row.fee_end_on = data.fee_end_on
        row.fee_late_slabs = list(data.fee_late_slabs or [])
        row.hall_ticket_rule = dict(data.hall_ticket_rule or {})
        row.result_release_at = data.result_release_at
        row.result_release_note = data.result_release_note
        row.status = data.status
        row.source_notice_ref = data.source_notice_ref
        row.source_document_id = data.source_document_id
        row.effective_from = data.effective_from
        row.effective_to = data.effective_to
        row.created_by = created_by or None
        row.updated_at = datetime.now(UTC)

    async def _get(self, tenant_id: str, series_id: int) -> ExamSeries | None:
        return await self.session.scalar(
            select(ExamSeries).where(
                ExamSeries.id == series_id, ExamSeries.institution_id == tenant_id
            )
        )

    async def list(
        self,
        tenant_id: str,
        term_id: str | None = None,
        exam_kind: str | None = None,
    ) -> list[dict[str, Any]]:
        stmt = select(ExamSeries).where(ExamSeries.institution_id == tenant_id)
        if term_id:
            stmt = stmt.where(ExamSeries.term_id == term_id)
        if exam_kind:
            stmt = stmt.where(ExamSeries.exam_kind == exam_kind)
        rows = (
            await self.session.scalars(
                stmt.order_by(ExamSeries.starts_on, ExamSeries.code, ExamSeries.version_no)
            )
        ).all()
        return [self.serialize(row) for row in rows]

    async def get(self, tenant_id: str, series_id: int) -> dict[str, Any] | None:
        row = await self._get(tenant_id, series_id)
        return self.serialize(row) if row else None

    async def create(
        self, tenant_id: str, data: ExamSeriesInput, created_by: str
    ) -> dict[str, Any]:
        data.validate()
        await self._validate_relations(tenant_id, data)
        duplicate = await self.session.scalar(
            select(ExamSeries.id).where(
                ExamSeries.institution_id == tenant_id,
                ExamSeries.code == data.code.strip(),
                ExamSeries.version_no == 1,
            )
        )
        if duplicate is not None:
            raise ExamSeriesError("code already exists for this institution")
        row = ExamSeries(institution_id=tenant_id, version_no=1)
        self._apply(row, data, created_by)
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def update(
        self, tenant_id: str, series_id: int, data: ExamSeriesInput, created_by: str
    ) -> dict[str, Any]:
        """Publish a new version and supersede the old one; never rewrite history."""
        data.validate()
        await self._validate_relations(tenant_id, data)
        old = await self._get(tenant_id, series_id)
        if old is None:
            raise LookupError("Exam series not found")
        duplicate = await self.session.scalar(
            select(ExamSeries.id).where(
                ExamSeries.institution_id == tenant_id,
                ExamSeries.code == data.code.strip(),
                ExamSeries.version_no == old.version_no + 1,
            )
        )
        if duplicate is not None:
            raise ExamSeriesError("next version already exists")
        if old.status == "published":
            old.status = "superseded"
        new = ExamSeries(
            institution_id=tenant_id,
            version_no=old.version_no + 1,
            effective_from=data.effective_from or old.effective_from,
        )
        self._apply(new, data, created_by)
        new.effective_from = data.effective_from or old.effective_from
        self.session.add(new)
        await self.session.commit()
        await self.session.refresh(new)
        return self.serialize(new)

    async def set_status(
        self, tenant_id: str, series_id: int, status: str
    ) -> dict[str, Any]:
        if status not in EXAM_SERIES_STATUSES:
            raise ExamSeriesError(f"status must be one of {sorted(EXAM_SERIES_STATUSES)}")
        row = await self._get(tenant_id, series_id)
        if row is None:
            raise LookupError("Exam series not found")
        row.status = status
        row.updated_at = datetime.now(UTC)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)
