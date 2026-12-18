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
    collect_args = {
        "student_id": body.student_id,
        "amount": body.amount,
        "mode": body.mode,
        "head_id": body.head_id,
        "agreement_id": body.agreement_id,
        "reference": body.reference,
        "received_from": body.received_from,
        "received_by": ctx.user_id,
        "period_label": body.period_label,
        "remarks": body.remarks,
        "campus_id": body.campus_id,
    }
    try:
        # A cheque-mode receipt with structured cheque details also registers the
        # cheque for clearance in the SAME transaction: either both land or neither.
        if body.mode == "cheque" and body.cheque_no:
            if not ctx.institution_id:
                raise HTTPException(status_code=403, detail="TENANT_REQUIRED")
            from app.modules.accounts.service import AccountsError, AccountsService

            factory = get_session_factory()
            async with factory() as session:
                try:
                    receipt = await FeeService.collect(session=session, **collect_args)
                    await AccountsService.receive_cheque(
                        ctx.institution_id,
                        ctx.user_id,
                        {
                            "cheque_no": body.cheque_no,
                            "bank_name": body.bank_name,
                            "cheque_date": body.cheque_date.isoformat() if body.cheque_date else None,
                            "amount": body.amount,
                            "student_id": body.student_id,
                            "firm_id": body.firm_id,
                            "fee_receipt_id": receipt["id"],
                            "party_name": body.received_from,
                            "narration": body.remarks
                            or f"Fee cheque received against receipt {receipt['number']}",
                        },
                        session=session,
                    )
                    await session.commit()
                except AccountsError as exc:
                    await session.rollback()
                    raise HTTPException(
                        status_code=400, detail=str(exc).replace("_", " ")
                    ) from exc
                except Exception:
                    await session.rollback()
                    raise
            return receipt
        return await FeeService.collect(**collect_args)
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
        result = await FeeService.request_refund(
            student_id=body.student_id,
            amount=body.amount,
            reason=body.reason,
            receipt_id=body.receipt_id,
            head_id=body.head_id,
            agreement_id=body.agreement_id,
            requested_by=ctx.user_id,
            actor_capabilities=ctx.permissions,
        )
        from app.services.storage.artifact_binding import bind_attachments
        from app.services.storage.artifact_service import ArtifactServiceError

        try:
            await bind_attachments(
                entity_type="fee_refund",
                entity_id=result["id"],
                artifact_ids=body.attachment_ids,
                actor_id=ctx.user_id,
            )
        except ArtifactServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"error_code": exc.code, "message": exc.message},
            ) from exc
        return result
    except FeeError as exc:
        raise _fail(exc) from exc


@router.get("/ledger/{student_id}")
async def ledger(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.ledger(session, student_id)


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
