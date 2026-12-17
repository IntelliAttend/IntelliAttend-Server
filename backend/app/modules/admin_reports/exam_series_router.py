"""Exam series administration API."""

import logging
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.academic.exam_series_service import (
    ExamSeriesError,
    ExamSeriesInput,
    ExamSeriesService,
    assert_exam_series_authority,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v2/admin/calendar/exam-series", tags=["Admin: Exam Series"]
)


class ExamSeriesCreate(BaseModel):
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
    fee_late_slabs: list[dict] | None = None
    hall_ticket_rule: dict | None = None
    result_release_at: datetime | None = None
    result_release_note: str | None = None
    status: str = "draft"
    source_notice_ref: str | None = None
    source_document_id: int | None = None
    effective_from: date | None = None
    effective_to: date | None = None

    def to_input(self) -> ExamSeriesInput:
        return ExamSeriesInput(**self.model_dump())


class StatusUpdate(BaseModel):
    status: str


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


def _require_authority(ctx: AuthContext) -> None:
    try:
        assert_exam_series_authority(ctx)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("")
async def list_series(
    term_id: str | None = Query(None),
    exam_kind: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExamSeriesService(session).list(_tenant(ctx), term_id, exam_kind)


@router.get("/{series_id}")
async def get_series(series_id: int, ctx: AuthContext = Depends(authorize())):
    factory = get_session_factory()
    async with factory() as session:
        result = await ExamSeriesService(session).get(_tenant(ctx), series_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Exam series not found")
        return result


@router.post("", status_code=201)
async def create_series(
    body: ExamSeriesCreate,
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
            return await ExamSeriesService(session).create(_tenant(ctx), data, ctx.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{series_id}")
async def update_series(
    series_id: int,
    body: ExamSeriesCreate,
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
            return await ExamSeriesService(session).update(
                _tenant(ctx), series_id, data, ctx.user_id
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/{series_id}/status")
async def set_series_status(
    series_id: int,
    body: StatusUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_authority(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExamSeriesService(session).set_status(
                _tenant(ctx), series_id, body.status
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
