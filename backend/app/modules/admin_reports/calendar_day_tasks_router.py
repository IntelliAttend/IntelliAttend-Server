"""Calendar day task API — tasks/events/reminders for a specific date."""

import logging
from datetime import date, time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.academic.calendar_day_task_service import (
    CalendarDayTaskService,
    DayTaskError,
    DayTaskInput,
    assert_day_task_authority,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/calendar/day-tasks", tags=["Admin: Calendar Day Tasks"])


class DayTaskCreate(BaseModel):
    target_date: date
    title: str
    task_type: str = "task"
    status: str = "planned"
    start_time: str | None = None
    end_time: str | None = None
    notes: str | None = None
    assignee_id: str | None = None

    def to_input(self) -> DayTaskInput:
        return DayTaskInput(
            target_date=self.target_date,
            title=self.title,
            task_type=self.task_type,
            status=self.status,
            start_time=_parse_time(self.start_time),
            end_time=_parse_time(self.end_time),
            notes=self.notes,
            assignee_id=self.assignee_id,
        )


class StatusUpdate(BaseModel):
    status: str


def _parse_time(value: str | None) -> time | None:
    if not value:
        return None
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise DayTaskError("time values must be HH:MM") from exc


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


def _require_admin(ctx: AuthContext) -> None:
    try:
        assert_day_task_authority(ctx)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


def _bad(exc: ValueError, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail=str(exc))


@router.get("")
async def list_day_tasks(
    day: date = Query(..., description="YYYY-MM-DD"),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        return await CalendarDayTaskService(session).list_for_date(_tenant(ctx), day)


@router.get("/markers")
async def day_task_markers(
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    ctx: AuthContext = Depends(authorize()),
):
    """Task counts by date for the month grid."""
    import calendar

    from_date = date(year, month, 1)
    to_date = date(year, month, calendar.monthrange(year, month)[1])
    factory = get_session_factory()
    async with factory() as session:
        return await CalendarDayTaskService(session).marker_counts(
            _tenant(ctx), from_date, to_date
        )


@router.post("", status_code=201)
async def create_day_task(
    body: DayTaskCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_admin(ctx)
    try:
        data = body.to_input()
    except ValueError as exc:
        raise _bad(exc) from exc
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CalendarDayTaskService(session).create(
                _tenant(ctx), data, ctx.user_id
            )
        except ValueError as exc:
            raise _bad(exc) from exc


@router.put("/{task_id}")
async def update_day_task(
    task_id: int,
    body: DayTaskCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_admin(ctx)
    try:
        data = body.to_input()
    except ValueError as exc:
        raise _bad(exc) from exc
    factory = get_session_factory()
    async with factory() as session:
        service = CalendarDayTaskService(session)
        try:
            return await service.update(_tenant(ctx), task_id, data, ctx.user_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise _bad(exc) from exc


@router.patch("/{task_id}/status")
async def set_day_task_status(
    task_id: int,
    body: StatusUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CalendarDayTaskService(session).set_status(
                _tenant(ctx), task_id, body.status
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise _bad(exc) from exc


@router.delete("/{task_id}")
async def delete_day_task(
    task_id: int,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        if not await CalendarDayTaskService(session).delete(_tenant(ctx), task_id):
            raise HTTPException(status_code=404, detail="Day task not found")
        return {"deleted": True}
