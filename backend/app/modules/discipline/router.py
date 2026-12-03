"""Discipline API.

  POST /api/v1/discipline/categories          create a category
  POST /api/v1/discipline/types                create a type
  POST /api/v1/discipline/records             record something
  GET  /api/v1/discipline/students/{id}       a student's record
  POST /api/v1/discipline/records/{id}/resolve close a record
  GET  /api/v1/discipline/students/{id}/exit-blocking  what blocks their TC
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.scoped import gated_scoped_student
from app.services.discipline_service import DisciplineError, DisciplineService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/discipline", tags=["Discipline"])


class CategoryCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)


class TypeCreate(BaseModel):
    category_code: str = Field(..., min_length=1, max_length=40)
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=150)
    severity: str = Field("minor", description="minor | major | severe")
    blocks_exit: bool = False


class RecordCreate(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    type_code: str = Field(..., min_length=1, max_length=40)
    details: str | None = None
    action_taken: str | None = None
    occurred_on: str | None = None


class ResolveRequest(BaseModel):
    comment: str | None = None


@router.post("/categories")
async def create_category(
    body: CategoryCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.DISCIPLINE_MANAGE])),
):
    try:
        return await DisciplineService.create_category(code=body.code, name=body.name)
    except DisciplineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/types")
async def create_type(
    body: TypeCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.DISCIPLINE_MANAGE])),
):
    try:
        return await DisciplineService.create_type(
            category_code=body.category_code,
            code=body.code,
            name=body.name,
            severity=body.severity,
            blocks_exit=body.blocks_exit,
        )
    except DisciplineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/records")
async def create_record(
    body: RecordCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.DISCIPLINE_MANAGE])),
):
    try:
        return await DisciplineService.record(
            student_id=body.student_id,
            type_code=body.type_code,
            details=body.details,
            action_taken=body.action_taken,
            occurred_on=body.occurred_on,
            recorded_by=ctx.user_id,
        )
    except DisciplineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/students/{student_id}")
async def student_records(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.DISCIPLINE_VIEW])),
    _scope: AuthContext = Depends(gated_scoped_student()),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await DisciplineService.list_for_student(session, student_id)}


@router.get("/students/{student_id}/exit-blocking")
async def exit_blocking(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.DISCIPLINE_VIEW])),
    _scope: AuthContext = Depends(gated_scoped_student()),
):
    factory = get_session_factory()
    async with factory() as session:
        return {
            "student_id": student_id,
            "items": await DisciplineService.outstanding_for_exit(session, student_id),
        }


@router.post("/records/{record_id}/resolve")
async def resolve_record(
    record_id: str,
    body: ResolveRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.DISCIPLINE_MANAGE])),
):
    try:
        return await DisciplineService.resolve(
            record_id, actor_id=ctx.user_id, comment=body.comment
        )
    except DisciplineError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
