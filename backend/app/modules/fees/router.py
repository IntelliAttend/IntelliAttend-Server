"""Fees API - what a student owes, pays, and gets back.

  POST /api/v1/fees/firms                  create a billing family
  POST /api/v1/fees/heads                  create a fee head
  GET  /api/v1/fees/catalogue              firms with their heads
  POST /api/v1/fees/structures             create a fee template
  POST /api/v1/fees/agreements             apply a template to a student
  POST /api/v1/fees/receipts               take a payment
  POST /api/v1/fees/adjustments            record a waiver or correction
  POST /api/v1/fees/refunds                raise a refund request
  GET  /api/v1/fees/ledger/{student_id}    agreed, paid, due - always recomputed
  GET  /api/v1/fees/dues                   students with dues
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.modules.fees.schemas import (
    FeeAdjustRequest,
    FeeApplyRequest,
    FeeCollectRequest,
    FeeFirmCreate,
    FeeHeadCreate,
    FeeRefundRequest,
    FeeStructureCreate,
    FeeRolloverRequest,
    FeeStructureReviseRequest,
)
from app.services.fee_service import FeeError, FeeNotFoundError, FeeService, FeeStateError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/fees", tags=["Fees"])


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, FeeNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, FeeStateError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/firms")
async def create_firm(
    body: FeeFirmCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE])),
):
    try:
        return await FeeService.create_firm(code=body.code, name=body.name, description=body.description)
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/heads")
async def create_head(
    body: FeeHeadCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE])),
):
    try:
        return await FeeService.create_head(
            firm_code=body.firm_code,
            code=body.code,
            name=body.name,
            recurrence=body.recurrence,
            is_mandatory=body.is_mandatory,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.get("/catalogue")
async def catalogue(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.list_catalogue(session)


@router.get("/structures")
async def list_structures(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW])),
):
    """Every fee structure, so the office can pick one to agree."""
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await FeeService.list_structures(session)}


@router.post("/structures")
async def create_structure(
    body: FeeStructureCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE])),
):
    try:
        return await FeeService.create_structure(
            code=body.code,
            name=body.name,
            lines=[ln.model_dump() for ln in body.lines],
            programme_id=body.programme_id,
            campus_id=body.campus_id,
            academic_year=body.academic_year,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/structures/{structure_id}/revise")
async def revise_structure(
    structure_id: str,
    body: FeeStructureReviseRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE])),
):
    """Close the current version and open a new one (C4)."""
    try:
        return await FeeService.revise_structure(
            structure_id=structure_id,
            lines=[ln.model_dump() for ln in body.lines],
            name=body.name,
            effective_from=body.effective_from,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/agreements")
async def apply_structure(
    body: FeeApplyRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE])),
):
    try:
        return await FeeService.apply_structure(
            student_id=body.student_id,
            structure_code=body.structure_code,
            academic_year=body.academic_year,
            admission_id=body.admission_id,
            agreed_by=ctx.user_id,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/receipts")
async def collect(
    body: FeeCollectRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_COLLECT])),
):
    try:
        return await FeeService.collect(
            student_id=body.student_id,
            amount=body.amount,
            mode=body.mode,
            head_id=body.head_id,
            agreement_id=body.agreement_id,
            reference=body.reference,
            received_from=body.received_from,
            received_by=ctx.user_id,
            period_label=body.period_label,
            academic_year=body.academic_year,
            remarks=body.remarks,
            campus_id=body.campus_id,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/adjustments")
async def adjust(
    body: FeeAdjustRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE])),
):
    try:
        return await FeeService.adjust(
            student_id=body.student_id,
            amount=body.amount,
            kind=body.kind,
            head_id=body.head_id,
            agreement_id=body.agreement_id,
            academic_year=body.academic_year,
            reason=body.reason,
            created_by=ctx.user_id,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/refunds")
async def request_refund(
    body: FeeRefundRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REFUND_SUBMIT])),
):
    try:
        return await FeeService.request_refund(
            student_id=body.student_id,
            amount=body.amount,
            reason=body.reason,
            receipt_id=body.receipt_id,
            head_id=body.head_id,
            agreement_id=body.agreement_id,
            requested_by=ctx.user_id,
            actor_capabilities=ctx.permissions,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/rollover")
async def roll_over_fees(
    body: FeeRolloverRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE])),
):
    """Move a cohort onto the next academic year's fee, audited."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await FeeService.roll_over_year(
                session,
                from_year=body.from_year,
                to_year=body.to_year,
                structure_code=body.structure_code,
                student_ids=body.student_ids,
                actor_id=ctx.user_id,
            )
        except Exception as exc:
            raise _fail(exc) from exc


@router.get("/ledger/{student_id}")
async def ledger(
    student_id: str,
    academic_year: str | None = Query(None, description="YYYY-YY; defaults to current"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.ledger(session, student_id, academic_year=academic_year)


@router.get("/dues")
async def dues(
    limit: int = Query(200, ge=1, le=1000),
    include_clear: bool = Query(False, description="Include students with nothing due."),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {
            "students": await FeeService.due_students(
                session, limit=limit, only_with_due=not include_clear
            )
        }
