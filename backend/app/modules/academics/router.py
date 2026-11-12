"""Academics API.

  POST /api/v1/academics/grade-scales            create a scale and its bands
  GET  /api/v1/academics/grade-scales            list the scales
  GET  /api/v1/academics/report-cards/{cycle_id}       every candidate's card
  GET  /api/v1/academics/report-cards/{cycle_id}/{student_id}   one card
  GET  /api/v1/academics/transcript/{student_id}   every mark ever earned
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.services.academics_service import (
    AcademicsError,
    GradeScaleService,
    ReportCardService,
    TranscriptService,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/academics", tags=["Academics"])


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
