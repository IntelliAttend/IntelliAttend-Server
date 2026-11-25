"""Progression API - promotion, transfer, alumni.

  POST /api/v1/progression/promotions      propose a promotion
  POST /api/v1/progression/transfers       propose a mid-course change
  GET  /api/v1/progression/promotions/{id} read one
  GET  /api/v1/progression/transfers/{id}  read one
  POST /api/v1/progression/{kind}/{id}/act approve | reject | apply | cancel
  GET  /api/v1/progression/alumni          the alumni directory
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.modules.progression.schemas import (
    ProgressionAct,
    PromotionRequest,
    TransferRequest,
)
from app.services.progression_service import (
    ProgressionError,
    ProgressionNotFoundError,
    ProgressionService,
    ProgressionStateError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/progression", tags=["Progression"])


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, ProgressionNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ProgressionStateError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/promotions")
async def request_promotion(
    body: PromotionRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.PROMOTION_APPROVE])),
):
    try:
        return await ProgressionService.request_promotion(
            student_id=body.student_id,
            to_section_id=body.to_section_id,
            to_programme_id=body.to_programme_id,
            to_academic_year=body.to_academic_year,
            new_roll_number=body.new_roll_number,
            reason=body.reason,
            requested_by=ctx.user_id,
        )
    except ProgressionError as exc:
        raise _fail(exc) from exc


@router.post("/transfers")
async def request_transfer(
    body: TransferRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.PROMOTION_APPROVE])),
):
    try:
        return await ProgressionService.request_transfer(
            student_id=body.student_id,
            kind=body.kind,
            to_section_id=body.to_section_id,
            to_programme_id=body.to_programme_id,
            effective_from=body.effective_from,
            reason=body.reason,
            requested_by=ctx.user_id,
        )
    except ProgressionError as exc:
        raise _fail(exc) from exc


class BulkPromotionRequest(BaseModel):
    from_section_id: str = Field(..., min_length=1, max_length=50)
    to_section_id: str = Field(..., min_length=1, max_length=50)
    to_academic_year: str | None = Field(None, max_length=9)
    to_programme_id: str | None = Field(None, max_length=20)
    reason: str | None = None


@router.post("/bulk")
async def bulk_promote(
    body: BulkPromotionRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.PROMOTION_APPROVE])),
):
    """Propose a promotion for every student in a section.

    Each student still gets their own promotion, so the office can still
    stop one of them. The bulk run is a convenience, not a way around the
    workflow.
    """
    try:
        return await ProgressionService.bulk_promote_section(
            from_section_id=body.from_section_id,
            to_section_id=body.to_section_id,
            to_academic_year=body.to_academic_year,
            to_programme_id=body.to_programme_id,
            reason=body.reason,
            requested_by=ctx.user_id,
        )
    except ProgressionError as exc:
        raise _fail(exc) from exc


@router.get("/promotions/{record_id}")
async def get_promotion(
    record_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.PROMOTION_APPROVE])),
):
    factory = get_session_factory()
    async with factory() as session:
        out = await ProgressionService.get(session, "promotion", record_id)
    if out is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Promotion not found")
    return out


@router.get("/transfers/{record_id}")
async def get_transfer(
    record_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.PROMOTION_APPROVE])),
):
    factory = get_session_factory()
    async with factory() as session:
        out = await ProgressionService.get(session, "transfer", record_id)
    if out is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transfer not found")
    return out


@router.post("/{kind}/{record_id}/act")
async def act_on_record(
    kind: str,
    record_id: str,
    body: ProgressionAct,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.PROMOTION_APPROVE])),
):
    if kind not in ("promotion", "transfer"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Unknown progression record"
        )
    try:
        return await ProgressionService.act(
            kind,
            record_id,
            body.action,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
            comment=body.comment,
        )
    except ProgressionError as exc:
        raise _fail(exc) from exc


@router.get("/alumni")
async def list_alumni(
    request: Request,
    search: str | None = Query(None, max_length=150),
    limit: int = Query(100, ge=1, le=500),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.PROMOTION_APPROVE])),
):
    from app.core.tenancy.scoped import request_scope, scoped_section_ids

    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
        section_ids = await scoped_section_ids(session, ctx.institution_id, resource_ids)
        return {"items": await ProgressionService.list_alumni(
            session, limit=limit, search=search, section_ids=section_ids,
        )}
