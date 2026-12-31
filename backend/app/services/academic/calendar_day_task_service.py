"""Tenant-scoped day task administration.

A day task is generic work attached to a date — a task, event, reminder or
follow-up. It is independent of the day's declaration kind, so the terminology
stays correct whatever the calendar says about that date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.calendar_day_task import TASK_STATUSES, TASK_TYPES, CalendarDayTask


class DayTaskError(ValueError):
    """Invalid day task data."""


@dataclass(frozen=True)
class DayTaskInput:
    target_date: date
    title: str
    task_type: str = "task"
    status: str = "planned"
    start_time: time | None = None
    end_time: time | None = None
    notes: str | None = None
    assignee_id: str | None = None

    def validate(self) -> None:
        if not self.title or not self.title.strip():
            raise DayTaskError("title must not be empty")
        if self.task_type not in TASK_TYPES:
            raise DayTaskError(f"task_type must be one of {sorted(TASK_TYPES)}")
        if self.status not in TASK_STATUSES:
            raise DayTaskError(f"status must be one of {sorted(TASK_STATUSES)}")
        if self.end_time is not None and self.start_time is None:
            raise DayTaskError("start_time is required when end_time is set")
        if self.start_time and self.end_time and self.end_time < self.start_time:
            raise DayTaskError("end_time must be on or after start_time")


def assert_day_task_authority(ctx: Any) -> None:
    """Only a caller with config:update may author day tasks; reads remain open."""
    from app.core.rbac.permissions import Permission

    if Permission.CONFIG_UPDATE not in getattr(ctx, "permissions", []):
        raise PermissionError("Only an administrator may manage day tasks")


class CalendarDayTaskService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def serialize(row: CalendarDayTask) -> dict[str, Any]:
        return {
            "id": row.id,
            "target_date": row.target_date.isoformat(),
            "title": row.title,
            "notes": row.notes,
            "task_type": row.task_type,
            "status": row.status,
            "start_time": row.start_time.strftime("%H:%M") if row.start_time else None,
            "end_time": row.end_time.strftime("%H:%M") if row.end_time else None,
            "assignee_id": row.assignee_id,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    async def list_for_date(self, tenant_id: str, day: date) -> list[dict[str, Any]]:
        rows = (
            await self.session.scalars(
                select(CalendarDayTask)
                .where(
                    CalendarDayTask.institution_id == tenant_id,
                    CalendarDayTask.target_date == day,
                )
                .order_by(CalendarDayTask.start_time, CalendarDayTask.id)
            )
        ).all()
        return [self.serialize(row) for row in rows]

    async def marker_counts(
        self, tenant_id: str, from_date: date, to_date: date
    ) -> dict[str, int]:
        """Date → task count, used to draw markers on the calendar grid."""
        rows = (
            await self.session.scalars(
                select(CalendarDayTask.target_date).where(
                    CalendarDayTask.institution_id == tenant_id,
                    CalendarDayTask.target_date >= from_date,
                    CalendarDayTask.target_date <= to_date,
                )
            )
        ).all()
        counts: dict[str, int] = {}
        for day in rows:
            key = day.isoformat()
            counts[key] = counts.get(key, 0) + 1
        return counts

    def _apply(self, row: CalendarDayTask, data: DayTaskInput, created_by: str) -> None:
        row.target_date = data.target_date
        row.title = data.title.strip()
        row.notes = data.notes
        row.task_type = data.task_type
        row.status = data.status
        row.start_time = data.start_time
        row.end_time = data.end_time
        row.assignee_id = data.assignee_id or None
        row.created_by = created_by or None

    async def create(
        self, tenant_id: str, data: DayTaskInput, created_by: str
    ) -> dict[str, Any]:
        data.validate()
        row = CalendarDayTask(institution_id=tenant_id)
        self._apply(row, data, created_by)
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def update(
        self, tenant_id: str, task_id: int, data: DayTaskInput, created_by: str
    ) -> dict[str, Any]:
        data.validate()
        row = await self._get(tenant_id, task_id)
        if row is None:
            raise LookupError("Day task not found")
        self._apply(row, data, created_by)
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def set_status(
        self, tenant_id: str, task_id: int, status: str
    ) -> dict[str, Any]:
        if status not in TASK_STATUSES:
            raise DayTaskError(f"status must be one of {sorted(TASK_STATUSES)}")
        row = await self._get(tenant_id, task_id)
        if row is None:
            raise LookupError("Day task not found")
        row.status = status
        await self.session.commit()
        await self.session.refresh(row)
        return self.serialize(row)

    async def _get(self, tenant_id: str, task_id: int) -> CalendarDayTask | None:
        return await self.session.scalar(
            select(CalendarDayTask).where(
                CalendarDayTask.id == task_id,
                CalendarDayTask.institution_id == tenant_id,
            )
        )

    async def delete(self, tenant_id: str, task_id: int) -> bool:
        row = await self._get(tenant_id, task_id)
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.commit()
        return True
