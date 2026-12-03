"""Admissions API - the head of the student spine.

  POST /api/v1/admissions                    record an enquiry (Stage 0)
  GET  /api/v1/admissions                    list, filter by state/campus
  GET  /api/v1/admissions/{id}               read one
  POST /api/v1/admissions/{id}/act           submit | agree_fee | approve | reject | cancel
  POST /api/v1/admissions/{id}/enrol         create the student (Stage 3)
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.modules.admissions.schemas import (
    AdmissionAct,
    AdmissionCreate,
    AdmissionEnrol,
)
from app.modules.admissions.service import (
    AdmissionError,
    AdmissionNotFoundError,
    AdmissionService,
    AdmissionStateError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admissions", tags=["Admissions"])


@router.post("")
async def create_admission(
    body: AdmissionCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    try:
        return await AdmissionService.create_enquiry(
            body.model_dump(), created_by=ctx.user_id
        )
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("")
async def list_admissions(
    state: str | None = Query(None, max_length=40),
    campus_id: str | None = Query(None, max_length=20),
    section_id: str | None = Query(None, max_length=50),
    search: str | None = Query(None, max_length=150),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    factory = get_session_factory()
    async with factory() as session:
        items, total = await AdmissionService.list_admissions(
            session,
            state=state,
            campus_id=campus_id,
            section_id=section_id,
            search=search,
            limit=limit,
            offset=offset,
        )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.put("/{admission_id}")
async def update_admission(
    admission_id: str,
    body: AdmissionCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    try:
        return await AdmissionService.update_enquiry(
            admission_id, body.model_dump(), actor_id=ctx.user_id
        )
    except AdmissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdmissionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/{admission_id}")
async def get_admission(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    factory = get_session_factory()
    async with factory() as session:
        out = await AdmissionService.get(session, admission_id)
    if out is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Admission not found"
        )
    return out


@router.post("/{admission_id}/act")
async def act_on_admission(
    admission_id: str,
    body: AdmissionAct,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_APPROVE])),
):
    try:
        return await AdmissionService.act(
            admission_id,
            body.action,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
            comment=body.comment,
            fee_structure_id=body.fee_structure_id,
        )
    except AdmissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdmissionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{admission_id}/enrol")
async def enrol_admission(
    admission_id: str,
    body: AdmissionEnrol,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_ENROL])),
):
    try:
        return await AdmissionService.enrol(
            admission_id,
            roll_number=body.roll_number,
            academic_year=body.academic_year,
            semester=body.semester,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
        )
    except AdmissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdmissionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
