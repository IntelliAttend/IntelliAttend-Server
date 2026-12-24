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

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.idempotency import (
    IdempotencyConflictError,
    begin_idempotency,
    complete_idempotency,
)
from app.core.rbac.permissions import Permission
from app.modules.fees.schemas import (
    FeeAdjustRequest,
    FeeApplyRequest,
    FeeCollectRequest,
    FeeFirmCreate,
    FeeFirmUpdate,
    FeeHeadCreate,
    FeeReceiptCancelRequest,
    FeeRefundPayRequest,
    FeeRefundRequest,
    FeeRolloverRequest,
    FeeStructureCreate,
    FeeStructureReviseRequest,
)
from app.services.fee_service import FeeError, FeeNotFoundError, FeeService, FeeStateError
from app.utils.sanitize import sanitize_text

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/fees", tags=["Fees"])


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, FeeNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, FeeStateError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _html(value: object) -> str:
    """Encode a value before it enters an HTML text node.

    All fee HTML responses use this single helper. It reuses the repo's
    sanitize_text helper so escaping is consistent with the report exporter.
    """
    if value is None:
        return ""
    return sanitize_text(str(value)) or ""


@router.post("/firms")
async def create_firm(
    body: FeeFirmCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.create_firm(code=body.code, name=body.name, description=body.description)
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/heads")
async def create_head(
    body: FeeHeadCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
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


@router.put("/firms/{code}")
async def update_firm(
    code: str,
    body: FeeFirmUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.update_firm(
            code=code, name=body.name, description=body.description
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/firms/{code}/deactivate")
async def deactivate_firm(
    code: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.deactivate_firm(code=code)
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/heads/{code}/deactivate")
async def deactivate_head(
    code: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.deactivate_head(code=code)
    except FeeError as exc:
        raise _fail(exc) from exc


@router.get("/catalogue")
async def catalogue(
    include_inactive: bool = Query(False),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.list_catalogue(session, include_inactive=include_inactive)


@router.get("/structures")
async def list_structures(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    """Every fee structure, so the office can pick one to agree."""
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await FeeService.list_structures(session)}


@router.post("/structures")
async def create_structure(
    body: FeeStructureCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.create_structure(
            code=body.code,
            name=body.name,
            lines=[ln.model_dump() for ln in body.lines],
            programme_id=body.programme_id,
            campus_id=body.campus_id,
            service=body.service,
            academic_year=body.academic_year,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/structures/{structure_id}/revise")
async def revise_structure(
    structure_id: str,
    body: FeeStructureReviseRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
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
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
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
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_COLLECT, Permission.WORKFLOW_ADMIN])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    factory = get_session_factory()
    try:
        async with factory() as session:
            try:
                record, replay = await begin_idempotency(
                    session,
                    institution_id=ctx.institution_id,
                    key=idempotency_key,
                    endpoint="POST /api/v1/fees/receipts",
                    body=body,
                )
                if replay is not None:
                    return JSONResponse(
                        status_code=replay["status_code"], content=replay["body"]
                    )
                result = await FeeService.collect(
                    session=session,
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
                    account_id=body.account_id,
                    split_allocations=[s.model_dump() for s in body.split_allocations] if body.split_allocations else None,
                )
                await complete_idempotency(
                    session, record, status_code=200, response_body=result
                )
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": exc.code, "message": str(exc)},
        ) from exc
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/receipts/{receipt_id}/notify-whatsapp")
async def notify_receipt_whatsapp(
    receipt_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_COLLECT, Permission.FEE_VIEW])),
):
    """Send a formatted fee-receipt confirmation to the student's guardian."""
    from datetime import datetime as _dt
    from sqlalchemy import select

    from app.core.tenancy.repository import scope_select
    from app.models.fee import FeeHead
    from app.models.department import Section
    from app.models.institution import Institution
    from app.models.student_profile import StudentProfile
    from app.models.user import User
    from app.services.whatsapp_service import phone_to_jid, send_text

    factory = get_session_factory()
    async with factory() as session:
        receipt = await FeeService.get_receipt(session, receipt_id)
        student = scope_select(
            select(User).where(User.id == receipt["student_id"], User.institution_id == ctx.institution_id),
            User,
        )
        user = (await session.execute(student)).scalar_one_or_none()
        profile = (
            await session.execute(
                scope_select(select(StudentProfile).where(StudentProfile.user_id == receipt["student_id"]), StudentProfile)
            )
        ).scalar_one_or_none()
        phone = (profile.father_phone if profile else None) or (user.phone if user else None)
        jid = phone_to_jid(phone)
        if not jid:
            return {"delivery_status": "skipped", "reason": "NO_GUARDIAN_PHONE"}

        ledger = await FeeService.ledger(session, receipt["student_id"], academic_year=receipt.get("academic_year"))
        totals = ledger["totals"]
        name = user.name if user else receipt["student_id"]
        guardian = (profile.father_name if profile else None) or receipt.get("received_from") or "Guardian"
        school = (
            await session.execute(select(Institution).where(Institution.id == ctx.institution_id))
        ).scalar_one_or_none()
        school_name = school.display_name or school.name if school else "School"
        section_name = None
        if profile and profile.section_id:
            sec = (
                await session.execute(
                    scope_select(select(Section).where(Section.id == profile.section_id), Section)
                )
            ).scalar_one_or_none()
            section_name = sec.name if sec else None
        class_info = " · ".join(x for x in [profile.class_level if profile else None, section_name] if x)

        splits = receipt.get("split_allocations") or []
        head_ids = [s["head_id"] for s in splits if s.get("head_id")]
        head_rows = (
            await session.execute(scope_select(select(FeeHead).where(FeeHead.id.in_(head_ids)), FeeHead))
        ).scalars().all() if head_ids else []
        head_names = {h.id: h.name for h in head_rows}
        split_lines = "\n".join(
            f"• {head_names.get(s['head_id'], s['head_id'])}: ₹{float(s['amount']):,.2f}" for s in splits
        ) or f"• {receipt.get('head_id') or 'General fee'}: ₹{float(receipt['amount']):,.2f}"

        collector = "Admin"
        if receipt.get("received_by"):
            collector_user = (
                await session.execute(
                    select(User).where(User.id == receipt["received_by"], User.institution_id == ctx.institution_id)
                )
            ).scalar_one_or_none()
            if collector_user:
                collector = collector_user.name

        received_at = receipt.get("received_at")
        date_text = "—"
        if received_at:
            from zoneinfo import ZoneInfo

            dt = _dt.fromisoformat(received_at)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ZoneInfo("UTC"))
            date_text = dt.astimezone(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y, %I:%M %p")
        message = "\n".join([
            f"*{school_name}*",
            "_Fee Payment Confirmation_",
            "",
            f"Receipt No: {receipt['number']}",
            f"Date: {date_text}",
            f"Student: {name}" + (f" ({class_info})" if class_info else ""),
            f"Academic Year: {receipt.get('academic_year') or '—'}",
            f"Guardian: {guardian}",
            "",
            f"*Amount Paid Now: ₹{float(receipt['amount']):,.2f}*",
            "Fee Head Allocation:",
            split_lines,
            "",
            f"Total Fee: ₹{float(totals.get('agreed') or 0):,.2f}",
            f"Total Paid: ₹{float(totals.get('paid') or 0):,.2f}",
            f"Balance Payable: ₹{float(totals.get('due') or 0):,.2f}",
            "",
            f"Mode: {str(receipt.get('mode') or '').title()}",
            f"Paid By: {receipt.get('received_from') or guardian}",
            f"Collected By: {collector}",
            f"Remarks: {receipt.get('remarks') or 'None'}",
            "",
            "Thank you for your payment.",
            "— IntelliAttend",
        ])
        result = await send_text(jid, message, idempotency_key=f"fee-receipt-whatsapp:{receipt_id}")
        return {"delivery_status": "accepted" if result else "failed"}


@router.post("/receipts/{receipt_id}/cancel")
async def cancel_receipt(
    receipt_id: str,
    body: FeeReceiptCancelRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.cancel_receipt(
            receipt_id, actor_id=ctx.user_id, reason=body.reason
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/adjustments")
async def adjust(
    body: FeeAdjustRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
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


@router.post("/adjustments/{adjustment_id}/approve")
async def approve_adjustment(
    adjustment_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.approve_adjustment(adjustment_id, actor_id=ctx.user_id)
    except FeeError as exc:
        raise _fail(exc) from exc


class AdjustmentRejectRequest(BaseModel):
    reason: str | None = None


@router.post("/adjustments/{adjustment_id}/reject")
async def reject_adjustment(
    adjustment_id: str,
    body: AdjustmentRejectRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.reject_adjustment(adjustment_id, actor_id=ctx.user_id, reason=body.reason)
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/refunds")
async def request_refund(
    body: FeeRefundRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REFUND_SUBMIT, Permission.WORKFLOW_ADMIN])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    factory = get_session_factory()
    try:
        async with factory() as session:
            try:
                record, replay = await begin_idempotency(
                    session,
                    institution_id=ctx.institution_id,
                    key=idempotency_key,
                    endpoint="POST /api/v1/fees/refunds",
                    body=body,
                )
                if replay is not None:
                    return JSONResponse(
                        status_code=replay["status_code"], content=replay["body"]
                    )
                result = await FeeService.request_refund(
                    session=session,
                    student_id=body.student_id,
                    amount=body.amount,
                    reason=body.reason,
                    receipt_id=body.receipt_id,
                    head_id=body.head_id,
                    agreement_id=body.agreement_id,
                    requested_by=ctx.user_id,
                    actor_capabilities=ctx.permissions,
                )
                # school-dev: refunds may carry artifact attachments. Bind
                # them inside the idempotent transaction before committing.
                from app.services.storage.artifact_binding import bind_attachments
                from app.services.storage.artifact_service import ArtifactServiceError

                try:
                    await bind_attachments(
                        entity_type="fee_refund",
                        entity_id=result["id"],
                        artifact_ids=getattr(body, "attachment_ids", []),
                        actor_id=ctx.user_id,
                    )
                except ArtifactServiceError as exc:
                    raise HTTPException(
                        status_code=exc.status_code,
                        detail={"error_code": exc.code, "message": exc.message},
                    ) from exc
                await complete_idempotency(
                    session, record, status_code=200, response_body=result
                )
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": exc.code, "message": str(exc)},
        ) from exc
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/refunds/{refund_id}/pay")
async def pay_refund(
    refund_id: str,
    body: FeeRefundPayRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REFUND_PAY, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.mark_refund_paid(
            refund_id,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.post("/rollover")
async def roll_over_fees(
    body: FeeRolloverRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    """Move a cohort onto the next academic year's fee, audited."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await FeeService.roll_over_year(
                session,
                from_year=body.from_year,
                to_year=body.to_year,
                structure_code=body.structure_code,
                student_ids=body.student_ids,
                actor_id=ctx.user_id,
            )
            # The service flushes agreements and the outbox event; the route
            # owns the transaction and must commit before reporting success.
            await session.commit()
            return result
        except Exception as exc:
            raise _fail(exc) from exc


@router.get("/ledger/{student_id}")
async def ledger(
    student_id: str,
    academic_year: str | None = Query(None, description="YYYY-YY; defaults to current"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.ledger(session, student_id, academic_year=academic_year)


@router.get("/instalments/{student_id}")
async def instalments(
    student_id: str,
    academic_year: str | None = Query(None, description="YYYY-YY; defaults to current"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {
            "items": await FeeService.list_instalments(
                session, student_id, academic_year=academic_year
            )
        }


@router.get("/receipts")
async def list_receipts(
    student_id: str | None = Query(None),
    number: str | None = Query(None),
    include_cancelled: bool = Query(False),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    mode: str | None = Query(None),
    head_id: str | None = Query(None),
    academic_year: str | None = Query(None),
    received_by: str | None = Query(None),
    campus_id: str | None = Query(None),
    account_id: str | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await FeeService.list_receipts(
            session,
            student_id=student_id,
            number=number,
            limit=limit,
            include_cancelled=include_cancelled,
            date_from=date_from,
            date_to=date_to,
            mode=mode,
            head_id=head_id,
            academic_year=academic_year,
            received_by=received_by,
            campus_id=campus_id,
            account_id=account_id,
        )}


@router.get("/receipts/{receipt_id}")
async def get_receipt(
    receipt_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await FeeService.get_receipt(session, receipt_id)
        except FeeError as exc:
            raise _fail(exc) from exc


@router.get("/receipts/{receipt_id}/print")
async def print_receipt(
    receipt_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            r = await FeeService.get_receipt(session, receipt_id)
            html = f"""<html><body><h2>Fee Receipt {_html(r['number'])}</h2>
<p>Student: {_html(r['student_id'])}</p><p>Amount: {_html(r['amount'])}</p><p>Mode: {_html(r['mode'])}</p>
<p>Date: {_html(r['received_at'])}</p><p>Reference: {_html(r.get('reference') or '-')}</p>
<p>Remarks: {_html(r.get('remarks') or '-')}</p><p>Status: {_html('Cancelled' if r.get('cancelled_at') else 'Active')}</p>
</body></html>"""
            from fastapi.responses import HTMLResponse
            return HTMLResponse(content=html)
        except FeeError as exc:
            raise _fail(exc) from exc


@router.post("/receipts/{receipt_id}/reactivate")
async def reactivate_receipt(
    receipt_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.reactivate_receipt(receipt_id, actor_id=ctx.user_id)
    except FeeError as exc:
        raise _fail(exc) from exc


@router.get("/refunds")
async def list_refunds(
    student_id: str | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await FeeService.list_refunds(session, student_id=student_id, limit=limit)}


@router.get("/adjustments")
async def list_adjustments(
    student_id: str | None = Query(None),
    kind: str | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        items = await FeeService.list_adjustments(session, student_id=student_id, limit=limit)
        if kind:
            items = [i for i in items if i.get("kind") == kind]
        return {"items": items}


@router.get("/concessions")
async def list_concessions(
    student_id: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        items = await FeeService.list_adjustments(session, student_id=student_id, limit=1000)
        return {"items": [i for i in items if i.get("kind") in ("credit", "waiver", "concession")]}


@router.get("/advances")
async def list_advances(
    student_id: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        items = await FeeService.list_adjustments(session, student_id=student_id, limit=1000)
        return {"items": [i for i in items if i.get("kind") in ("debit", "advance")]}


@router.get("/reports/collection-summary")
async def collection_summary(
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    group_by: str = Query("day"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.collection_summary(session, date_from=date_from, date_to=date_to, group_by=group_by)


@router.get("/reports/collection-daily")
async def collection_daily(
    date: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.collection_summary(session, date_from=date, date_to=date, group_by="day")


@router.get("/reports/collection-between-dates")
async def collection_between_dates(
    date_from: str = Query(...),
    date_to: str = Query(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.collection_summary(session, date_from=date_from, date_to=date_to, group_by="day")


@router.get("/reports/dues-summary")
async def dues_summary(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.dues_summary(session)


@router.get("/reports/collection-rows")
async def collection_rows(
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    limit: int = Query(500, ge=1, le=2000),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await FeeService.collection_rows(session, date_from=date_from, date_to=date_to, limit=limit)}


@router.get("/reports/student-transactions/{student_id}")
async def student_transactions(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.student_transactions(session, student_id)


@router.get("/reports/debt-analysis")
async def debt_analysis(
    limit: int = Query(500, ge=1, le=5000),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.debt_analysis(session, limit=limit)


@router.get("/reports/dues-projection")
async def dues_projection(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.dues_projection(session)


@router.get("/reports/branch-collection")
async def branch_collection(
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.branch_collection(session, date_from=date_from, date_to=date_to)


@router.get("/reports/student-fee-structure/{student_id}")
async def student_fee_structure_report(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await FeeService.student_fee_structure_report(session, student_id)


@router.get("/reports/intimation/{student_id}")
async def fee_intimation(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        ledger = await FeeService.ledger(session, student_id)
        t = ledger.get("totals", {})
        from fastapi.responses import HTMLResponse
        html = f"<html><body><h2>Fee Intimation</h2><p>Student: {_html(student_id)}</p><p>Agreed: {_html(t.get('agreed',0))}</p><p>Paid: {_html(t.get('paid',0))}</p><p>Due: {_html(t.get('due',0))}</p><p>Please clear dues at the earliest.</p></body></html>"
        return HTMLResponse(content=html)


@router.get("/reports/tax-certificate/{student_id}")
async def tax_certificate(
    student_id: str,
    academic_year: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        ledger = await FeeService.ledger(session, student_id, academic_year=academic_year)
        t = ledger.get("totals", {})
        from fastapi.responses import HTMLResponse
        html = f"<html><body><h2>Fee Income Tax Certificate</h2><p>Student: {_html(student_id)}</p><p>Academic Year: {_html(academic_year or 'current')}</p><p>Total Paid: {_html(t.get('paid',0))}</p><p>This is a system-generated certificate for fee payments recorded.</p></body></html>"
        return HTMLResponse(content=html)


class BulkPrintRequest(BaseModel):
    receipt_ids: list[str]


@router.post("/receipts/bulk-print")
async def bulk_print_receipts(
    body: BulkPrintRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        items = []
        for rid in body.receipt_ids[:200]:
            try:
                items.append(await FeeService.get_receipt(session, rid))
            except Exception:
                pass
        html = "<html><body>" + "".join(
            f"<div style='page-break-after:always'><h2>Receipt {_html(r['number'])}</h2><p>Student: {_html(r['student_id'])}</p><p>Amount: {_html(r['amount'])}</p><p>Mode: {_html(r['mode'])}</p><p>Date: {_html(r['received_at'])}</p><p>Status: {_html('Cancelled' if r.get('cancelled_at') else 'Active')}</p><hr/></div>"
            for r in items
        ) + "</body></html>"
        from fastapi.responses import HTMLResponse
        return HTMLResponse(content=html)


class ApplyGroupRequest(BaseModel):
    structure_code: str
    academic_year: str | None = None
    program_id: str | None = None
    section_id: str | None = None
    year: int | None = None
    limit: int = 500


@router.post("/structures/apply-group")
async def apply_structure_group(
    body: ApplyGroupRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            out = await FeeService.apply_structure_to_group(
                session, structure_code=body.structure_code, academic_year=body.academic_year,
                program_id=body.program_id, section_id=body.section_id, year=body.year, limit=body.limit,
            )
            await session.commit()
            return out
        except FeeError as exc:
            raise _fail(exc) from exc


@router.post("/online/collect")
async def online_collect_stub(
    body: FeeCollectRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_COLLECT, Permission.WORKFLOW_ADMIN])),
):
    try:
        return await FeeService.collect(
            student_id=body.student_id, amount=body.amount, mode="online",
            head_id=body.head_id, agreement_id=body.agreement_id, reference=body.reference,
            received_from=body.received_from, received_by=ctx.user_id, period_label=body.period_label,
            academic_year=body.academic_year, remarks=(body.remarks or "") + " [online-stub]", campus_id=body.campus_id,
        )
    except FeeError as exc:
        raise _fail(exc) from exc


@router.get("/online/pending")
async def online_pending(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    return {"items": [], "message": "Gateway integration pending - no payment gateway configured"}


@router.post("/online/{reference}/settle")
async def online_settle_stub(
    reference: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    return {"reference": reference, "status": "pending_gateway_integration", "message": "Configure payment gateway to settle online collections"}


@router.post("/online/{reference}/reject")
async def online_reject_stub(
    reference: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_MANAGE, Permission.WORKFLOW_ADMIN])),
):
    return {"reference": reference, "status": "pending_gateway_integration", "message": "Configure payment gateway to reject/settle online collections"}


@router.get("/fee-changes")
async def fee_changes(
    status_filter: str | None = Query(None, alias="status"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        items = await FeeService.list_adjustments(session, limit=1000)
        if status_filter == "pending":
            items = [i for i in items if not i.get("approved_at")]
        elif status_filter == "approved":
            items = [i for i in items if i.get("approved_at")]
        return {"items": items}


@router.get("/dues")
async def dues(
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    include_clear: bool = Query(False, description="Include students with nothing due."),
    academic_year: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FEE_VIEW, Permission.REPORT_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        res = await FeeService.due_students(
            session, limit=limit, offset=offset, only_with_due=not include_clear, academic_year=academic_year
        )
        return {
            "students": res["items"], "items": res["items"], "total": res["total"],
            "totals": res.get("totals", {"agreed": 0.0, "paid": 0.0, "due": 0.0}),
            "limit": res["limit"], "offset": res["offset"],
        }

