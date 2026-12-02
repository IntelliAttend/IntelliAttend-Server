"""Withdrawal API.

  GET  /api/v1/withdrawal/requests      list withdrawal requests
  POST /api/v1/withdrawal/requests      raise a withdrawal
  POST /api/v1/withdrawal/{id}/act       approve | reject | apply | cancel
  GET  /api/v1/withdrawal/students/{id}  a student's withdrawals
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.withdrawal_service import (
    WithdrawalError,
    WithdrawalService,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/withdrawal", tags=["Withdrawal"])


class WithdrawalCreate(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    category: str = Field(
        "other", description="removed | expelled | completed | transferred_out | other"
    )
    reason: str | None = None
    last_day: str | None = Field(None, max_length=20)


class WithdrawalAct(BaseModel):
    action: str = Field(..., min_length=2, max_length=40)
    comment: str | None = Field(None, max_length=2000)


@router.get("/requests")
async def list_withdrawals(
    status: str | None = None,
    limit: int = 200,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WITHDRAWAL_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {
            "items": await WithdrawalService.list_requests(session, status=status, limit=limit)
        }


@router.post("/requests")
async def create_withdrawal(
    body: WithdrawalCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WITHDRAWAL_APPROVE])),
):
    try:
        return await WithdrawalService.request(
            student_id=body.student_id,
            category=body.category,
            reason=body.reason,
            last_day=body.last_day,
            requested_by=ctx.user_id,
        )
    except WithdrawalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{withdrawal_id}/act")
async def act_on_withdrawal(
    withdrawal_id: str,
    body: WithdrawalAct,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WITHDRAWAL_APPROVE])),
):
    try:
        return await WithdrawalService.act(
            withdrawal_id,
            body.action,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
            comment=body.comment,
        )
    except WithdrawalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/students/{student_id}")
async def student_withdrawals(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WITHDRAWAL_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await WithdrawalService.list_for_student(session, student_id)}
