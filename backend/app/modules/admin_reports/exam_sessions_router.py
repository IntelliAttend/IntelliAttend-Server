"""Exam session administration API."""

import logging
from datetime import date, time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.academic.exam_session_service import (
    ExamSessionError,
    ExamSessionInput,
    ExamSessionService,
    assert_exam_authority,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v2/admin/calendar/exam-sessions", tags=["Admin: Exam Sessions"]
)


class ExamSessionCreate(BaseModel):
    exam_name: str
    exam_date: date
    start_time: str
    end_time: str
    series: str | None = None
    session_label: str | None = None
    syllabus: str | None = None
    course_code: str | None = None
    section_id: str | None = None
    seating_start_time: str | None = None
    seating_end_time: str | None = None
    room_id: str | None = None
    declaration_id: int | None = None
    exam_series_id: int | None = None
    session_window: str | None = None
    status: str = "published"

    def to_input(self) -> ExamSessionInput:
        return ExamSessionInput(
            exam_name=self.exam_name,
            exam_date=self.exam_date,
            start_time=_time(self.start_time),
            end_time=_time(self.end_time),
            series=self.series,
            session_label=self.session_label,
            syllabus=self.syllabus,
            course_code=self.course_code,
            section_id=self.section_id,
            seating_start_time=_time(self.seating_start_time),
            seating_end_time=_time(self.seating_end_time),
            room_id=self.room_id,
            declaration_id=self.declaration_id,
            exam_series_id=self.exam_series_id,
            session_window=self.session_window,
            status=self.status,
        )


class StatusUpdate(BaseModel):
    status: str


def _time(value: str | None) -> time | None:
    if not value:
        return None
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise ExamSessionError("time values must be HH:MM") from exc


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


def _require_authority(ctx: AuthContext) -> None:
    try:
        assert_exam_authority(ctx)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("")
async def list_exam_sessions(
    day: date = Query(..., description="YYYY-MM-DD"),
    room_id: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExamSessionService(session).list_for_date(_tenant(ctx), day, room_id)


@router.post("", status_code=201)
async def create_exam_session(
    body: ExamSessionCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_authority(ctx)
    try:
        data = body.to_input()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExamSessionService(session).create(_tenant(ctx), data, ctx.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{exam_id}")
async def update_exam_session(
    exam_id: int,
    body: ExamSessionCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_authority(ctx)
    try:
        data = body.to_input()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExamSessionService(session).update(
                _tenant(ctx), exam_id, data, ctx.user_id
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/{exam_id}/status")
async def set_exam_session_status(
    exam_id: int,
    body: StatusUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_authority(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExamSessionService(session).set_status(_tenant(ctx), exam_id, body.status)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{exam_id}")
async def delete_exam_session(
    exam_id: int,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_authority(ctx)
    factory = get_session_factory()
    async with factory() as session:
        if not await ExamSessionService(session).delete(_tenant(ctx), exam_id):
            raise HTTPException(status_code=404, detail="Exam session not found")
        return {"deleted": True}
