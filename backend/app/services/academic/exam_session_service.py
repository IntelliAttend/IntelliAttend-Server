"""Exam session administration and resolution.

Exam sessions are first-class timeline items. The board and mobile apps ask
the server to resolve them for a room/date/time; they never read a free-text
payload or compute the exam window locally.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timekernel.engine import CalendarEngine
from app.core.timekernel.registry import CATEGORIES
from app.core.timekernel.terms import TermResolver
from app.models.exam_series import ExamSeries
from app.models.exam_session import EXAM_SESSION_STATUSES, ExamSession


class ExamSessionError(ValueError):
    """Invalid exam session data."""


@dataclass(frozen=True)
class ExamSessionInput:
    exam_name: str
    exam_date: date
    start_time: time
    end_time: time
    series: str | None = None
    session_label: str | None = None
    syllabus: str | None = None
    course_code: str | None = None
    section_id: str | None = None
    seating_start_time: time | None = None
    seating_end_time: time | None = None
    room_id: str | None = None
    declaration_id: int | None = None
    exam_series_id: int | None = None
    session_window: str | None = None
    status: str = "published"

    def validate(self) -> None:
        if not self.exam_name or not self.exam_name.strip():
            raise ExamSessionError("exam_name must not be empty")
        if self.end_time <= self.start_time:
            raise ExamSessionError("end_time must be after start_time")
        if self.status not in EXAM_SESSION_STATUSES:
            raise ExamSessionError(f"status must be one of {sorted(EXAM_SESSION_STATUSES)}")
        if self.seating_end_time and not self.seating_start_time:
            raise ExamSessionError("seating_start_time is required when seating_end_time is set")
        if self.session_window and self.session_window not in ("FN", "AN", "EVENING"):
            raise ExamSessionError("session_window must be one of FN, AN, EVENING")
        if self.exam_series_id is not None and self.exam_series_id <= 0:
            raise ExamSessionError("exam_series_id must be a positive integer")


def assert_exam_authority(ctx: Any) -> None:
    """Admin keeps complete access; exam cell/principal may author exams."""
    role = (getattr(ctx, "role", "") or "").lower()
    allowed = CATEGORIES["exam"].authority_roles
    if role not in allowed:
        raise PermissionError(f"Role {role!r} may not manage exam sessions")


class ExamSessionService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def serialize(row: ExamSession) -> dict[str, Any]:
        return {
            "id": row.id,
            "institution_id": row.institution_id,
            "declaration_id": row.declaration_id,
            "exam_series_id": row.exam_series_id,
            "session_window": row.session_window,
            "exam_name": row.exam_name,
            "series": row.series,
            "session_label": row.session_label,
            "syllabus": row.syllabus,
            "course_code": row.course_code,
            "section_id": row.section_id,
            "exam_date": row.exam_date.isoformat(),
            "start_time": row.start_time.strftime("%H:%M"),
            "end_time": row.end_time.strftime("%H:%M"),
            "seating_start_time": (
                row.seating_start_time.strftime("%H:%M") if row.seating_start_time else None
            ),
            "seating_end_time": (
                row.seating_end_time.strftime("%H:%M") if row.seating_end_time else None
            ),
            "room_id": row.room_id,
            "status": row.status,
            "version_no": row.version_no,
            "created_by": row.created_by,
        }

    def _apply(self, row: ExamSession, data: ExamSessionInput, created_by: str) -> None:
        row.exam_name = data.exam_name.strip()
        row.series = data.series
        row.session_label = data.session_label
        row.syllabus = data.syllabus
        row.course_code = data.course_code
        row.section_id = data.section_id
        row.exam_date = data.exam_date
        row.start_time = data.start_time
        row.end_time = data.end_time
        row.seating_start_time = data.seating_start_time
        row.seating_end_time = data.seating_end_time
        row.room_id = data.room_id
        row.declaration_id = data.declaration_id
        row.exam_series_id = data.exam_series_id
        row.session_window = data.session_window
        row.status = data.status
        row.created_by = created_by or None

    async def list_for_date(
        self, tenant_id: str, day: date, room_id: str | None = None
    ) -> list[dict[str, Any]]:
        stmt = select(ExamSession).where(
            ExamSession.institution_id == tenant_id,
            ExamSession.exam_date == day,
            ExamSession.status != "cancelled",
        )
        if room_id:
            stmt = stmt.where(ExamSession.room_id == room_id)
        rows = (await self.session.scalars(stmt.order_by(ExamSession.start_time, ExamSession.id))).all()
        return [self.serialize(row) for row in rows]

    async def resolve_for_board(
        self, tenant_id: str, room_id: str, day: date, at_time: time
    ) -> list[dict[str, Any]]:
        """Published exam sessions active for a room at a given local date/time.

        The window is strictly half-open ``[start, end)`` with a deterministic
        ``ORDER BY start_time, id`` so back-to-back exams never both match at
        the boundary. An exam is never resolved outside an active academic
        term, or on a day the calendar explicitly declares a holiday.
        """
        term = await TermResolver(self.session).current(tenant_id, day)
        if term is None or term.status != "active" or not term.contains(day):
            return []
        profile = await CalendarEngine(self.session).resolve_day(tenant_id, day)
        if any(d.category_code == "holiday" for d in profile.declarations):
            return []

        rows = (
            await self.session.scalars(
                select(ExamSession)
                .where(
                    ExamSession.institution_id == tenant_id,
                    ExamSession.room_id == room_id,
                    ExamSession.exam_date == day,
                    ExamSession.status == "published",
                    ExamSession.start_time <= at_time,
                    ExamSession.end_time > at_time,
                )
                .order_by(ExamSession.start_time, ExamSession.id)
            )
        ).all()
        return [self.serialize(row) for row in rows]

    async def _validate_series(self, tenant_id: str, data: ExamSessionInput) -> None:
        if data.exam_series_id is None:
            return
        series = await self.session.scalar(
            select(ExamSeries).where(
                ExamSeries.id == data.exam_series_id,
                ExamSeries.institution_id == tenant_id,
                ExamSeries.status != "cancelled",
            )
        )
        if series is None:
            raise ExamSessionError("exam_series_id does not belong to this institution")
        if not series.starts_on <= data.exam_date <= series.ends_on:
            raise ExamSessionError("exam_date is outside the series window")
        if data.session_window and data.session_window not in series.session_windows:
            raise ExamSessionError("session_window is not allowed by this series")

    async def _get(self, tenant_id: str, exam_id: int) -> ExamSession | None:
        return await self.session.scalar(
            select(ExamSession).where(
                ExamSession.id == exam_id,
                ExamSession.institution_id == tenant_id,
            )
        )

    async def create(
        self, tenant_id: str, data: ExamSessionInput, created_by: str
    ) -> dict[str, Any]:
        data.validate()
        await self._validate_series(tenant_id, data)
        row = ExamSession(institution_id=tenant_id, version_no=1)
        self._apply(row, data, created_by)
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def update(
        self, tenant_id: str, exam_id: int, data: ExamSessionInput, created_by: str
    ) -> dict[str, Any]:
        data.validate()
        await self._validate_series(tenant_id, data)
        row = await self._get(tenant_id, exam_id)
        if row is None:
            raise LookupError("Exam session not found")
        self._apply(row, data, created_by)
        row.version_no += 1
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def set_status(self, tenant_id: str, exam_id: int, status: str) -> dict[str, Any]:
        if status not in EXAM_SESSION_STATUSES:
            raise ExamSessionError(f"status must be one of {sorted(EXAM_SESSION_STATUSES)}")
        row = await self._get(tenant_id, exam_id)
        if row is None:
            raise LookupError("Exam session not found")
        row.status = status
        row.version_no += 1
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def delete(self, tenant_id: str, exam_id: int) -> bool:
        row = await self._get(tenant_id, exam_id)
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.commit()
        return True
