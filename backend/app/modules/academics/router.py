"""Academics API.

  POST /api/v1/academics/terms                   create an academic term
  GET  /api/v1/academics/terms                   list terms
  POST /api/v1/academics/terms/{id}/confirm      confirm real dates
  POST /api/v1/academics/batches                 create an intake cohort
  GET  /api/v1/academics/batches                 list cohorts
  POST /api/v1/academics/grade-scales            create a scale and its bands
  GET  /api/v1/academics/grade-scales            list the scales
  GET  /api/v1/academics/report-cards/{cycle_id}       every candidate's card
  GET  /api/v1/academics/report-cards/{cycle_id}/{student_id}   one card
  GET  /api/v1/academics/transcript/{student_id}   every mark ever earned
"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.time import utc_now
from app.models.academic_term import AcademicTerm
from sqlalchemy import select
from app.services.academic.batch_service import BatchService
from app.services.academics_service import (
    AcademicsError,
    GradeScaleService,
    ReportCardService,
    TranscriptService,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/academics", tags=["Academics"])


class TermCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=30)
    name: str = Field(..., min_length=1, max_length=80)
    academic_year: str = Field(..., min_length=7, max_length=7, description="YYYY-YY")
    semester: str = Field(..., min_length=1, max_length=20)
    term_scheme: str = Field("semester", description="annual | semester")
    term_no: int | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    source: str = Field("confirmed", description="confirmed | observed | convention")


class TermConfirm(BaseModel):
    starts_on: date
    ends_on: date


class BatchCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=30)
    name: str = Field(..., min_length=1, max_length=80)
    admission_year: int = Field(..., ge=1900, le=2200)
    program_id: str | None = None
    regulation_id: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None


@router.post("/terms", status_code=status.HTTP_201_CREATED)
async def create_term(
    body: TermCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_MANAGE])),
):
    from app.services.academic.term_service import TermError, TermService

    try:
        return await TermService.create(**body.model_dump())
    except TermError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/terms")
async def list_terms(
    academic_year: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_VIEW])),
):
    from app.services.academic.term_service import TermError, TermService

    try:
        factory = get_session_factory()
        async with factory() as session:
            return {"items": await TermService.list_terms(session, academic_year=academic_year)}
    except TermError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/terms/{term_id}/activate")
async def activate_term(
    term_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_MANAGE])),
):
    """Make a term the active admission year for its institution."""
    factory = get_session_factory()
    async with factory() as session:
        term = guard_fetch_or_none(
            (
                await session.execute(
                    scope_select(select(AcademicTerm).where(AcademicTerm.id == term_id), AcademicTerm)
                )
            ).scalar_one_or_none()
        )
        if term is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic term not found")
        if term.status != "active":
            term.status = "active"
            term.updated_at = utc_now()
            await session.commit()
        return {"id": term.id, "status": term.status, "academic_year": term.academic_year}


@router.post("/terms/{term_id}/confirm")
async def confirm_term(
    term_id: str,
    body: TermConfirm,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_MANAGE])),
):
    from app.services.academic.term_service import TermError, TermService

    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TermService.confirm_dates(
                session, term_id, starts_on=body.starts_on, ends_on=body.ends_on
            )
        except TermError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/batches", status_code=status.HTTP_201_CREATED)
async def create_batch(
    body: BatchCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_MANAGE])),
):
    from app.services.academic.batch_service import BatchError, BatchService

    try:
        return await BatchService.create(**body.model_dump())
    except BatchError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/batches")
async def list_batches(
    admission_year: int | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await BatchService.list_batches(session, admission_year=admission_year)}


class GradeBandSpec(BaseModel):
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=80)
    min_percentage: float = Field(..., ge=0, le=100)
    max_percentage: float = Field(..., ge=0, le=100)
    grade_point: float | None = None
    is_passing: bool = False


class GradeScaleCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    name: str = Field(..., min_length=1, max_length=120)
    bands: list[GradeBandSpec] = Field(..., min_length=1)
    passing_percentage: float = Field(33.0, ge=0, le=100)
    scope_type: str = Field("institution", description="institution | campus | department | programme")
    scope_id: str | None = Field(None, max_length=40)


@router.post("/grade-scales")
async def create_scale(
    body: GradeScaleCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_MANAGE])),
):
    try:
        return await GradeScaleService.create_scale(
            code=body.code,
            name=body.name,
            bands=[b.model_dump() for b in body.bands],
            passing_percentage=body.passing_percentage,
            scope_type=body.scope_type,
            scope_id=body.scope_id,
        )
    except AcademicsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/grade-scales")
async def list_scales(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_VIEW])),
):
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        return {"items": await GradeScaleService.list_scales(session)}


@router.get("/report-cards/{exam_cycle_id}")
async def section_report_cards(
    exam_cycle_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_VIEW])),
):
    try:
        return await ReportCardService.build_for_section(exam_cycle_id=exam_cycle_id)
    except AcademicsError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/report-cards/{exam_cycle_id}/{student_id}")
async def student_report_card(
    exam_cycle_id: str,
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_VIEW])),
):
    try:
        return await ReportCardService.build(
            student_id=student_id, exam_cycle_id=exam_cycle_id
        )
    except AcademicsError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/transcript/{student_id}")
async def transcript(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACADEMIC_VIEW])),
):
    return await TranscriptService.build(student_id=student_id)
