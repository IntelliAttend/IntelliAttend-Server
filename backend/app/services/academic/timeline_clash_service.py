"""Pre-publish clash detection for the resolved timeline.

A notice that double-books a room or a section must not become published
truth. The detector is intentionally conservative: it blocks on evidence,
never silently rewrites an existing schedule.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.exam_session import ExamSession


class ClashError(ValueError):
    """Published truth would contain a conflict."""


@dataclass(frozen=True)
class Clash:
    kind: str
    message: str
    exam_session_ids: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "message": self.message,
            "exam_session_ids": list(self.exam_session_ids),
        }


def _overlaps(a_start: time, a_end: time, b_start: time, b_end: time) -> bool:
    return a_start < b_end and b_start < a_end


class TimelineClashService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def exam_session_clashes(
        self,
        tenant_id: str,
        *,
        on_date: date | None = None,
        series_id: int | None = None,
    ) -> list[Clash]:
        stmt = select(ExamSession).where(
            ExamSession.institution_id == tenant_id,
            ExamSession.status != "cancelled",
        )
        if on_date is not None:
            stmt = stmt.where(ExamSession.exam_date == on_date)
        if series_id is not None:
            stmt = stmt.where(ExamSession.exam_series_id == series_id)
        rows = list((await self.session.scalars(stmt)).all())

        clashes: list[Clash] = []
        for i, first in enumerate(rows):
            for second in rows[i + 1 :]:
                if first.exam_date != second.exam_date:
                    continue
                if not _overlaps(first.start_time, first.end_time, second.start_time, second.end_time):
                    continue
                ids = (first.id, second.id)
                if first.room_id and first.room_id == second.room_id:
                    clashes.append(
                        Clash(
                            kind="room_double_booked",
                            message=f"Room {first.room_id} is double-booked on {first.exam_date}",
                            exam_session_ids=ids,
                        )
                    )
                if first.section_id and first.section_id == second.section_id:
                    clashes.append(
                        Clash(
                            kind="section_double_booked",
                            message=(
                                f"Section {first.section_id} has overlapping exams "
                                f"on {first.exam_date}"
                            ),
                            exam_session_ids=ids,
                        )
                    )
        return clashes

    async def assert_no_exam_clashes(
        self,
        tenant_id: str,
        *,
        on_date: date | None = None,
        series_id: int | None = None,
    ) -> None:
        clashes = await self.exam_session_clashes(tenant_id, on_date=on_date, series_id=series_id)
        if clashes:
            raise ClashError("; ".join(clash.message for clash in clashes))
