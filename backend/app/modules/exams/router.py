"""Exams API - register, seat, mark, grade, publish.

  POST /api/v1/exams/types                    create an exam type
  GET  /api/v1/exams/types                    list exam types
  POST /api/v1/exams/grade-scales             create a grading scheme
  POST /api/v1/exams/cycles                   create an exam cycle
  GET  /api/v1/exams/cycles                   list cycles
  GET  /api/v1/exams/cycles/{id}              read one
  POST /api/v1/exams/cycles/{id}/subjects     add a subject
  POST /api/v1/exams/cycles/{id}/register     register the roster as candidates
  POST /api/v1/exams/cycles/{id}/seating      allocate seats across rooms
  GET  /api/v1/exams/cycles/{id}/seat-map     the seat map for a room (the board view)
  POST /api/v1/exams/cycles/{id}/marks        enter marks
  POST /api/v1/exams/cycles/{id}/evaluate     grade and total
  POST /api/v1/exams/cycles/{id}/act          schedule | approve | conduct | publish
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import gated_feature_flag
from app.core.tenancy.seats import gated_module_seat
from app.modules.exams.schemas import (
    ExamAct,
    ExamCycleCreate,
    ExamSubjectCreate,
    ExamTypeCreate,
    GradeScaleCreate,
    MarksEntry,
    SeatingAllocate,
)
from app.services.exam_service import (
    ExamError,
    ExamNotFoundError,
    ExamService,
    ExamStateError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/exams", tags=["Exams"])


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, ExamNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ExamStateError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/types")
async def create_exam_type(
    body: ExamTypeCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_MANAGE])),
):
    try:
        return await ExamService.create_exam_type(
            code=body.code,
            name=body.name,
            weight=body.weight,
            is_public=body.is_public,
        )
    except ExamError as exc:
        raise _fail(exc) from exc


@router.get("/types")
async def list_exam_types(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await ExamService.list_exam_types(session)}


@router.post("/grade-scales")
async def create_grade_scale(
    body: GradeScaleCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_MANAGE])),
):
    try:
        return await ExamService.create_grade_scale(
            code=body.code,
            name=body.name,
            bands=[b.model_dump() for b in body.bands],
            passing_percentage=body.passing_percentage,
            scope_type=body.scope_type,
            scope_id=body.scope_id,
        )
    except ExamError as exc:
        raise _fail(exc) from exc


@router.post("/cycles")
async def create_cycle(
    body: ExamCycleCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_MANAGE])),
):
    try:
        return await ExamService.create_cycle(
            exam_type_code=body.exam_type_code,
            name=body.name,
            section_id=body.section_id,
            programme_id=body.programme_id,
            academic_year=body.academic_year,
            term_id=body.term_id,
            exam_date=body.exam_date,
            passing_percentage=body.passing_percentage,
            created_by=ctx.user_id,
        )
    except ExamError as exc:
        raise _fail(exc) from exc


@router.get("/cycles")
async def list_cycles(
    status_filter: str | None = Query(None, alias="status", max_length=40),
    limit: int = Query(100, ge=1, le=500),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await ExamService.list_cycles(session, status=status_filter, limit=limit)}


@router.get("/cycles/{exam_cycle_id}")
async def get_cycle(
    exam_cycle_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        out = await ExamService.get_cycle(session, exam_cycle_id)
    if out is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exam cycle not found")
    return out


@router.post("/cycles/{exam_cycle_id}/subjects")
async def add_subject(
    exam_cycle_id: str,
    body: ExamSubjectCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_MANAGE])),
):
    try:
        return await ExamService.add_subject(
            exam_cycle_id=exam_cycle_id,
            subject_code=body.subject_code,
            name=body.name,
            max_marks=body.max_marks,
            weight=body.weight,
            exam_date=body.exam_date,
        )
    except ExamError as exc:
        raise _fail(exc) from exc


@router.post("/cycles/{exam_cycle_id}/register")
async def register_candidates(
    exam_cycle_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_MANAGE])),
    _seat: AuthContext = Depends(gated_module_seat("examinations")),
):
    try:
        return await ExamService.register_from_roster(exam_cycle_id=exam_cycle_id)
    except ExamError as exc:
        raise _fail(exc) from exc


@router.post("/cycles/{exam_cycle_id}/seating")
async def allocate_seating(
    exam_cycle_id: str,
    body: SeatingAllocate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_MANAGE])),
    _flag: AuthContext = Depends(gated_feature_flag("exam_automation")),
    _seat: AuthContext = Depends(gated_module_seat("examinations")),
):
    try:
        return await ExamService.allocate_seating(
            exam_cycle_id=exam_cycle_id, room_ids=body.room_ids
        )
    except ExamError as exc:
        raise _fail(exc) from exc


@router.get("/cycles/{exam_cycle_id}/seat-map")
async def seat_map(
    exam_cycle_id: str,
    room_id: str = Query(..., max_length=50),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExamService.seat_map(session, exam_cycle_id, room_id)


@router.post("/cycles/{exam_cycle_id}/marks")
async def enter_marks(
    exam_cycle_id: str,
    body: MarksEntry,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_MANAGE])),
):
    try:
        return await ExamService.enter_marks(
            exam_cycle_id=exam_cycle_id,
            marks=[m.model_dump() for m in body.marks],
            entered_by=ctx.user_id,
        )
    except ExamError as exc:
        raise _fail(exc) from exc


@router.post("/cycles/{exam_cycle_id}/evaluate")
async def evaluate(
    exam_cycle_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_MANAGE])),
    _flag: AuthContext = Depends(gated_feature_flag("exam_automation")),
    _seat: AuthContext = Depends(gated_module_seat("examinations")),
):
    try:
        return await ExamService.evaluate(exam_cycle_id=exam_cycle_id)
    except ExamError as exc:
        raise _fail(exc) from exc


@router.post("/cycles/{exam_cycle_id}/act")
async def act_on_cycle(
    exam_cycle_id: str,
    body: ExamAct,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_APPROVE])),
):
    try:
        return await ExamService.act(
            exam_cycle_id,
            body.action,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
            comment=body.comment,
        )
    except ExamError as exc:
        raise _fail(exc) from exc
