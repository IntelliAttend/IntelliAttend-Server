"""Group Executive Overview & cost-allocation APIs — read-only org engine."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.authorization import AuthContext
from app.core.tenancy.context import system_context
from app.core.tenancy.org_session import (
    ALL_ORG_ROLES,
    WRITE_ORG_ROLES,
    OrgAuthContext,
    authorize_org,
    org_read_session,
)
from app.core.time import utc_now
from app.models.org_cost_allocation import OrgCostAllocation
from app.models.platform_audit import PlatformAuditEvent
from app.modules.org import service
from app.modules.org.schemas import CostAllocationCreate, CostAllocationUpdate
from app.modules.org.service import _money

router = APIRouter(prefix="/api/v1/org", tags=["Organization Overview"])
ZERO = Decimal("0")


def _parse_institution_ids(institution_ids: list[str] | None) -> list[str] | None:
    if not institution_ids:
        return None
    out: list[str] = []
    for raw in institution_ids:
        for part in raw.split(","):
            clean = part.strip()
            if clean and clean not in out:
                out.append(clean)
    return out or None


def _default_range(from_date: date | None, to_date: date | None) -> tuple[date, date]:
    today = utc_now().date()
    return (from_date or today.replace(day=1), to_date or today)


@router.get("/overview/summary")
async def overview_summary(
    from_date: date | None = None,
    to_date: date | None = None,
    institution_ids: list[str] | None = Query(None),
    ctx: OrgAuthContext = Depends(authorize_org(ALL_ORG_ROLES)),
):
    start, end = _default_range(from_date, to_date)
    async with org_read_session(
        ctx, _parse_institution_ids(institution_ids), endpoint="/api/v1/org/overview/summary"
    ) as (session, verified, verified_ids):
        return await service.summary(session, ctx, verified, verified_ids, start, end)


@router.get("/overview/attendance")
async def overview_attendance(
    from_date: date | None = None,
    to_date: date | None = None,
    institution_ids: list[str] | None = Query(None),
    ctx: OrgAuthContext = Depends(authorize_org(ALL_ORG_ROLES)),
):
    start, end = _default_range(from_date, to_date)
    async with org_read_session(
        ctx, _parse_institution_ids(institution_ids), endpoint="/api/v1/org/overview/attendance"
    ) as (session, verified, verified_ids):
        return await service.attendance(session, ctx, verified, verified_ids, start, end)


@router.get("/overview/finance")
async def overview_finance(
    from_date: date | None = None,
    to_date: date | None = None,
    institution_ids: list[str] | None = Query(None),
    ctx: OrgAuthContext = Depends(authorize_org(ALL_ORG_ROLES)),
):
    start, end = _default_range(from_date, to_date)
    async with org_read_session(
        ctx, _parse_institution_ids(institution_ids), endpoint="/api/v1/org/overview/finance"
    ) as (session, verified, verified_ids):
        return await service.finance(session, ctx, verified, verified_ids, start, end)


@router.get("/overview/admissions")
async def overview_admissions(
    from_date: date | None = None,
    to_date: date | None = None,
    institution_ids: list[str] | None = Query(None),
    ctx: OrgAuthContext = Depends(authorize_org(ALL_ORG_ROLES)),
):
    start, end = _default_range(from_date, to_date)
    async with org_read_session(
        ctx, _parse_institution_ids(institution_ids), endpoint="/api/v1/org/overview/admissions"
    ) as (session, verified, verified_ids):
        return await service.admissions(session, ctx, verified, verified_ids, start, end)


@router.get("/cost-allocations")
async def list_cost_allocations(
    ctx: OrgAuthContext = Depends(authorize_org(ALL_ORG_ROLES)),
):
    async with org_read_session(
        ctx, endpoint="/api/v1/org/cost-allocations"
    ) as (session, _verified, verified_ids):
        rows = (
            await session.execute(
                select(OrgCostAllocation)  # audit-exempt: org-scoped rules filtered by organization_id
                .where(OrgCostAllocation.organization_id == ctx.organization_id)
                .order_by(OrgCostAllocation.created_at.desc())
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "organization_id": r.organization_id,
                "source_institution_id": r.source_institution_id,
                "target_institution_id": r.target_institution_id,
                "cost_category": r.cost_category,
                "allocation_method": r.allocation_method,
                "weight_percent": float(r.weight_percent) if r.weight_percent is not None else None,
                "effective_from": r.effective_from.isoformat(),
                "effective_to": r.effective_to.isoformat() if r.effective_to else None,
                "is_active": r.is_active,
                "notes": r.notes,
                "in_scope": r.source_institution_id in verified_ids and r.target_institution_id in verified_ids,
            }
            for r in rows
        ]


async def _verified_org_institutions(session, org_id: str) -> list[str]:
    from app.models.institution import Institution

    return list(
        (
            await session.execute(
                select(Institution.id).where(
                    Institution.organization_id == org_id, Institution.status != "archived"
                )
            )
        ).scalars().all()
    )


def _audit(session: Any, ctx: OrgAuthContext, action: str, detail: dict) -> None:
    session.add(
        PlatformAuditEvent(
            id=f"pa_{uuid4().hex[:24]}",
            actor_id=ctx.uid,
            actor_email=ctx.email or None,
            action=action,
            detail=detail,
        )
    )


def _validate_rule_fields(body: CostAllocationCreate | CostAllocationUpdate, *, create: bool) -> None:
    method = getattr(body, "allocation_method", None)
    weight = getattr(body, "weight_percent", None)
    if create and method not in ("fixed_percent", "headcount_proportional", "equal_split"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_ALLOCATION_METHOD"})
    if method is not None and method not in ("fixed_percent", "headcount_proportional", "equal_split"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_ALLOCATION_METHOD"})
    if method == "fixed_percent" and (weight is None or weight <= 0 or weight > 100):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_WEIGHT_PERCENT"})
    if method != "fixed_percent" and weight is not None:
        raise HTTPException(status_code=422, detail={"error_code": "WEIGHT_ONLY_FOR_FIXED_PERCENT"})


async def _check_fixed_percent_cap(
    session, ctx: OrgAuthContext, source_id: str, category: str, weight: Decimal, exclude_id: str | None = None
):
    existing = (
        await session.execute(
            select(OrgCostAllocation).where(
                OrgCostAllocation.organization_id == ctx.organization_id,
                OrgCostAllocation.source_institution_id == source_id,
                OrgCostAllocation.cost_category == category,
                OrgCostAllocation.allocation_method == "fixed_percent",
                OrgCostAllocation.is_active.is_(True),
            )
        )
    ).scalars().all()
    total = sum(
        (Decimal(str(r.weight_percent)) for r in existing if r.id != exclude_id and r.weight_percent is not None),
        Decimal("0"),
    ) + weight
    if total > Decimal("100.00"):
        raise HTTPException(status_code=409, detail={"error_code": "FIXED_PERCENT_EXCEEDS_100"})


@router.post("/cost-allocations", status_code=status.HTTP_201_CREATED)
async def create_cost_allocation(
    body: CostAllocationCreate,
    ctx: OrgAuthContext = Depends(authorize_org(WRITE_ORG_ROLES)),
):
    _validate_rule_fields(body, create=True)
    from app.core.database import get_session_factory

    factory = get_session_factory()
    with system_context("org-cost-allocation-write"):
        async with factory() as session:
            verified = await _verified_org_institutions(session, ctx.organization_id)
            if body.source_institution_id not in verified or body.target_institution_id not in verified:
                raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
            if body.source_institution_id == body.target_institution_id:
                raise HTTPException(status_code=422, detail={"error_code": "SOURCE_EQUALS_TARGET"})
            if body.allocation_method == "fixed_percent":
                await _check_fixed_percent_cap(
                    session, ctx, body.source_institution_id, body.cost_category, Decimal(str(body.weight_percent))
                )
            row = OrgCostAllocation(
                id=f"oca_{uuid4().hex[:40]}",
                organization_id=ctx.organization_id,
                source_institution_id=body.source_institution_id,
                target_institution_id=body.target_institution_id,
                cost_category=body.cost_category,
                allocation_method=body.allocation_method,
                weight_percent=body.weight_percent,
                effective_from=body.effective_from,
                effective_to=body.effective_to,
                is_active=True,
                notes=body.notes,
                created_by=ctx.uid,
            )
            session.add(row)
            _audit(session, ctx, "ORG_COST_ALLOCATION_CREATED", {"rule_id": row.id, "organization_id": ctx.organization_id})
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise HTTPException(status_code=409, detail={"error_code": "DUPLICATE_ACTIVE_RULE"})
            await session.refresh(row)
            return {"id": row.id, "organization_id": row.organization_id,
                    "source_institution_id": row.source_institution_id,
                    "target_institution_id": row.target_institution_id,
                    "allocation_method": row.allocation_method, "is_active": row.is_active}


@router.patch("/cost-allocations/{rule_id}")
async def patch_cost_allocation(
    rule_id: str,
    body: CostAllocationUpdate,
    ctx: OrgAuthContext = Depends(authorize_org(WRITE_ORG_ROLES)),
):
    _validate_rule_fields(body, create=False)
    from app.core.database import get_session_factory

    factory = get_session_factory()
    with system_context("org-cost-allocation-write"):
        async with factory() as session:
            row = await session.get(  # audit-exempt: org-scoped rule checked against ctx.organization_id below
                OrgCostAllocation, rule_id
            )
            if row is None or row.organization_id != ctx.organization_id:
                raise HTTPException(status_code=404, detail={"error_code": "RULE_NOT_FOUND"})
            data = body.model_dump(exclude_unset=True)
            if "allocation_method" in data:
                row.allocation_method = data["allocation_method"]
            if "cost_category" in data:
                row.cost_category = data["cost_category"]
            if "weight_percent" in data:
                row.weight_percent = data["weight_percent"]
            if "effective_from" in data and data["effective_from"] is not None:
                row.effective_from = data["effective_from"]
            if "effective_to" in data:
                row.effective_to = data["effective_to"]
            if "is_active" in data and data["is_active"] is not None:
                row.is_active = data["is_active"]
            if "notes" in data:
                row.notes = data["notes"]
            if row.allocation_method == "fixed_percent" and row.is_active:
                await _check_fixed_percent_cap(
                    session, ctx, row.source_institution_id, row.cost_category,
                    Decimal(str(row.weight_percent)), exclude_id=row.id,
                )
            _audit(session, ctx, "ORG_COST_ALLOCATION_UPDATED", {"rule_id": row.id})
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise HTTPException(status_code=409, detail={"error_code": "DUPLICATE_ACTIVE_RULE"})
            return {"id": row.id, "is_active": row.is_active, "allocation_method": row.allocation_method}


@router.delete("/cost-allocations/{rule_id}")
async def delete_cost_allocation(
    rule_id: str,
    ctx: OrgAuthContext = Depends(authorize_org(WRITE_ORG_ROLES)),
):
    from app.core.database import get_session_factory

    factory = get_session_factory()
    with system_context("org-cost-allocation-write"):
        async with factory() as session:
            row = await session.get(  # audit-exempt: org-scoped rule checked against ctx.organization_id below
                OrgCostAllocation, rule_id
            )
            if row is None or row.organization_id != ctx.organization_id:
                raise HTTPException(status_code=404, detail={"error_code": "RULE_NOT_FOUND"})
            row.is_active = False
            _audit(session, ctx, "ORG_COST_ALLOCATION_DEACTIVATED", {"rule_id": row.id})
            await session.commit()
            return {"status": "ok", "id": row.id}


# ── Phase 3: Shared Services & Inter-Unit Settlements ─────────────────


def _serialize_shared_service(r: Any) -> dict[str, Any]:
    return {
        "id": r.id,
        "organization_id": r.organization_id,
        "service_domain": r.service_domain,
        "provider_institution_id": r.provider_institution_id,
        "consumer_institution_id": r.consumer_institution_id,
        "status": r.status,
        "billing_mode": r.billing_mode,
    }


@router.get("/shared-services")
async def list_shared_services(ctx: OrgAuthContext = Depends(authorize_org(ALL_ORG_ROLES))):
    from app.models.org_shared_service import OrgSharedService

    async with org_read_session(ctx, endpoint="/api/v1/org/shared-services") as (session, _v, _ids):
        rows = (
            await session.execute(
                select(OrgSharedService)
                .where(  # audit-exempt: org-scoped shared services filtered by organization_id
                    OrgSharedService.organization_id == ctx.organization_id
                )
                .order_by(OrgSharedService.service_domain, OrgSharedService.provider_institution_id)
            )
        ).scalars().all()
        return [_serialize_shared_service(r) for r in rows]


@router.post("/shared-services", status_code=status.HTTP_201_CREATED)
async def create_shared_service(
    body: dict,
    ctx: OrgAuthContext = Depends(authorize_org(WRITE_ORG_ROLES)),
):
    from app.core.database import get_session_factory
    from app.models.org_shared_service import OrgSharedService

    provider = str(body.get("provider_institution_id") or "")
    consumer = str(body.get("consumer_institution_id") or "")
    domain = str(body.get("service_domain") or "")
    billing = str(body.get("billing_mode") or "wing_collected")
    if domain not in ("transport", "hostel", "kitchen", "stores"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_SERVICE_DOMAIN"})
    if billing not in ("wing_collected", "provider_direct"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_BILLING_MODE"})
    if provider == consumer or not provider or not consumer:
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_SHARED_SERVICE_PAIR"})

    with system_context("org-shared-service-write"):
        factory = get_session_factory()
        async with factory() as session:
            verified = await _verified_org_institutions(session, ctx.organization_id)
            if provider not in verified or consumer not in verified:
                raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
            row = OrgSharedService(
                id=f"oss_{uuid4().hex[:40]}",
                organization_id=ctx.organization_id,
                service_domain=domain,
                provider_institution_id=provider,
                consumer_institution_id=consumer,
                status="active",
                billing_mode=billing,
                created_by=ctx.uid,
            )
            session.add(row)
            _audit(session, ctx, "ORG_SHARED_SERVICE_CREATED", {"link_id": row.id, "service_domain": domain})
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise HTTPException(status_code=409, detail={"error_code": "DUPLICATE_SHARED_SERVICE"})
            await session.refresh(row)
            return _serialize_shared_service(row)


@router.patch("/shared-services/{link_id}")
async def patch_shared_service(
    link_id: str,
    body: dict,
    ctx: OrgAuthContext = Depends(authorize_org(WRITE_ORG_ROLES)),
):
    from app.core.database import get_session_factory
    from app.models.org_shared_service import OrgSharedService

    with system_context("org-shared-service-write"):
        factory = get_session_factory()
        async with factory() as session:
            row = await session.get(  # audit-exempt: org-scoped shared service checked against ctx.organization_id
                OrgSharedService, link_id
            )
            if row is None or row.organization_id != ctx.organization_id:
                raise HTTPException(status_code=404, detail={"error_code": "SHARED_SERVICE_NOT_FOUND"})
            if "status" in body:
                if body["status"] not in ("active", "suspended", "revoked"):
                    raise HTTPException(status_code=422, detail={"error_code": "INVALID_STATUS"})
                row.status = body["status"]
            if "billing_mode" in body:
                if body["billing_mode"] not in ("wing_collected", "provider_direct"):
                    raise HTTPException(status_code=422, detail={"error_code": "INVALID_BILLING_MODE"})
                row.billing_mode = body["billing_mode"]
            _audit(session, ctx, "ORG_SHARED_SERVICE_UPDATED", {"link_id": row.id})
            await session.commit()
            return _serialize_shared_service(row)


@router.delete("/shared-services/{link_id}")
async def delete_shared_service(
    link_id: str,
    ctx: OrgAuthContext = Depends(authorize_org(WRITE_ORG_ROLES)),
):
    from app.core.database import get_session_factory
    from app.models.org_shared_service import OrgSharedService

    with system_context("org-shared-service-write"):
        factory = get_session_factory()
        async with factory() as session:
            row = await session.get(  # audit-exempt: org-scoped shared service checked against ctx.organization_id
                OrgSharedService, link_id
            )
            if row is None or row.organization_id != ctx.organization_id:
                raise HTTPException(status_code=404, detail={"error_code": "SHARED_SERVICE_NOT_FOUND"})
            row.status = "revoked"
            _audit(session, ctx, "ORG_SHARED_SERVICE_REVOKED", {"link_id": row.id})
            await session.commit()
            return {"status": "ok", "id": row.id}


@router.get("/shared-services/{service_domain}/students")
async def shared_service_students(
    service_domain: str,
    provider_institution_id: str = Query(...),
    ctx: OrgAuthContext = Depends(authorize_org(ALL_ORG_ROLES)),
):
    """Read-only student directory across provider + authorized consumer wings."""
    from app.core.tenancy.shared_services import list_shared_students

    async with org_read_session(
        ctx, [provider_institution_id], endpoint="/api/v1/org/shared-services/students"
    ) as (_session, _verified, _ids):
        students = await list_shared_students(provider_institution_id, service_domain)
        return {"provider_institution_id": provider_institution_id,
                "service_domain": service_domain, "students": students}


@router.get("/overview/settlements")
async def overview_settlements(
    from_date: date | None = None,
    to_date: date | None = None,
    ctx: OrgAuthContext = Depends(authorize_org(ALL_ORG_ROLES)),
):
    from sqlalchemy import case

    from app.models.fee import FeeReceipt, FeeRefund
    from app.models.fee_settlement import FeeReceiptAllocation, OrgSettlementTransfer

    start, end = _default_range(from_date, to_date)
    start_dt = datetime.combine(start, time.min).replace(tzinfo=None)
    end_dt = datetime.combine(end, time.max).replace(tzinfo=None)
    refund_ts = case(
        (FeeRefund.paid_at.is_not(None), FeeRefund.paid_at),
        else_=FeeRefund.updated_at,
    )
    async with org_read_session(ctx, endpoint="/api/v1/org/overview/settlements") as (session, _v, verified_ids):
        allocation_rows = (
            await session.execute(
                select(
                    FeeReceiptAllocation.receipt_id,
                    FeeReceiptAllocation.collecting_institution_id,
                    FeeReceiptAllocation.beneficiary_institution_id,
                    FeeReceiptAllocation.service_domain,
                    FeeReceiptAllocation.amount,
                )
                .join(FeeReceipt, FeeReceipt.id == FeeReceiptAllocation.receipt_id)
                .where(
                    FeeReceiptAllocation.organization_id == ctx.organization_id,
                    FeeReceiptAllocation.collecting_institution_id != FeeReceiptAllocation.beneficiary_institution_id,
                    FeeReceipt.cancelled_at.is_(None),
                    FeeReceipt.received_at >= start_dt,
                    FeeReceipt.received_at <= end_dt,
                )
            )
        ).all()
        refund_by_receipt = {
            str(rid): _money(amt)
            for rid, amt in (
                await session.execute(
                    select(FeeRefund.receipt_id, func.sum(FeeRefund.amount))
                    .where(
                        FeeRefund.institution_id.in_(verified_ids),
                        FeeRefund.receipt_id.is_not(None),
                        FeeRefund.status.in_(("approved", "paid")),
                        refund_ts >= start_dt,
                        refund_ts <= end_dt,
                    )
                    .group_by(FeeRefund.receipt_id)
                )
            ).all()
        }
        # Proportional refund deduction across a receipt's allocations so a
        # refunded inter-unit fee never leaves phantom payable balances.
        by_receipt: dict[str, list[tuple[str, str, str, Decimal]]] = {}
        for rid, c, b, d, amt in allocation_rows:
            if str(c) in verified_ids and str(b) in verified_ids:
                by_receipt.setdefault(str(rid), []).append((str(c), str(b), str(d), _money(amt)))
        adjusted: dict[tuple[str, str, str], Decimal] = {}
        deducted: dict[tuple[str, str, str], Decimal] = {}
        for rid, allocs in by_receipt.items():
            refund = refund_by_receipt.get(rid, ZERO)
            total_alloc = sum((a[3] for a in allocs), ZERO)
            remaining = min(refund, total_alloc)
            for idx, (c, b, d, amt) in enumerate(allocs):
                cut = (remaining if idx == len(allocs) - 1 else (refund * amt / total_alloc).quantize(Decimal("0.01"))) if total_alloc > 0 else ZERO
                cut = min(cut, amt, remaining)
                remaining -= cut
                key = (c, b, d)
                adjusted[key] = adjusted.get(key, ZERO) + (amt - cut)
                deducted[key] = deducted.get(key, ZERO) + cut
        collected = [(c, b, d, amt) for (c, b, d), amt in adjusted.items()]
        settled = (
            await session.execute(
                select(
                    OrgSettlementTransfer.from_institution_id,
                    OrgSettlementTransfer.to_institution_id,
                    OrgSettlementTransfer.service_domain,
                    func.sum(OrgSettlementTransfer.amount),
                )
                .where(
                    OrgSettlementTransfer.organization_id == ctx.organization_id,
                    OrgSettlementTransfer.transfer_date >= start,
                    OrgSettlementTransfer.transfer_date <= end,
                )
                .group_by(
                    OrgSettlementTransfer.from_institution_id,
                    OrgSettlementTransfer.to_institution_id,
                    OrgSettlementTransfer.service_domain,
                )
            )
        ).all()
    keys = {
        (str(c), str(b), str(d))
        for c, b, d, _amt in collected
        if c in verified_ids and b in verified_ids
    } | {
        (str(f), str(t), str(d))
        for f, t, d, _amt in settled
        if f in verified_ids and t in verified_ids
    }
    col_map = {(str(c), str(b), str(d)): _money(a) for c, b, d, a in collected}
    set_map = {(str(f), str(t), str(d)): _money(a) for f, t, d, a in settled}
    keys |= set(deducted)
    rows = []
    for c, b, d in sorted(keys):
        amount_collected = col_map.get((c, b, d), Decimal("0"))
        amount_settled = set_map.get((c, b, d), Decimal("0"))
        amount_refunded = deducted.get((c, b, d), Decimal("0"))
        rows.append({
            "collecting_institution_id": c,
            "beneficiary_institution_id": b,
            "service_domain": d,
            "collected_on_behalf": float(amount_collected),
            "refunds_deducted": float(amount_refunded),
            "settled_amount": float(amount_settled),
            "net_payable_balance": float(amount_collected - amount_settled),
        })
    return {
        "organization": {"id": ctx.organization_id},
        "date_range": {"from_date": start.isoformat(), "to_date": end.isoformat()},
        "rows": rows,
        "totals": {
            "collected_on_behalf": float(sum((Decimal(str(r["collected_on_behalf"])) for r in rows), Decimal("0"))),
            "refunds_deducted": float(sum((Decimal(str(r["refunds_deducted"])) for r in rows), Decimal("0"))),
            "settled_amount": float(sum((Decimal(str(r["settled_amount"])) for r in rows), Decimal("0"))),
            "net_payable_balance": float(sum((Decimal(str(r["net_payable_balance"])) for r in rows), Decimal("0"))),
        },
    }


@router.post("/settlement-transfers", status_code=status.HTTP_201_CREATED)
async def create_settlement_transfer(
    body: dict,
    ctx: OrgAuthContext = Depends(authorize_org(WRITE_ORG_ROLES)),
):
    from app.core.database import get_session_factory
    from app.models.fee_settlement import OrgSettlementTransfer

    from_id = str(body.get("from_institution_id") or "")
    to_id = str(body.get("to_institution_id") or "")
    domain = str(body.get("service_domain") or "")
    amount = Decimal(str(body.get("amount") or "0"))
    if domain not in ("tuition", "hostel", "transport", "kitchen", "stores", "other"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_SERVICE_DOMAIN"})
    if amount <= 0:
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_AMOUNT"})
    if from_id == to_id or not from_id or not to_id:
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_TRANSFER_PAIR"})
    transfer_date = date.fromisoformat(str(body.get("transfer_date") or utc_now().date().isoformat()))
    with system_context("org-settlement-write"):
        factory = get_session_factory()
        async with factory() as session:
            verified = await _verified_org_institutions(session, ctx.organization_id)
            if from_id not in verified or to_id not in verified:
                raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
            row = OrgSettlementTransfer(
                id=f"ost_{uuid4().hex[:40]}",
                organization_id=ctx.organization_id,
                from_institution_id=from_id,
                to_institution_id=to_id,
                service_domain=domain,
                amount=amount,
                transfer_date=transfer_date,
                reference_no=body.get("reference_no"),
                notes=body.get("notes"),
                recorded_by=ctx.uid,
            )
            session.add(row)
            _audit(session, ctx, "ORG_SETTLEMENT_TRANSFER_RECORDED", {"transfer_id": row.id})
            await session.commit()
            await session.refresh(row)
            return {"id": row.id, "from_institution_id": from_id, "to_institution_id": to_id,
                    "service_domain": domain, "amount": float(amount),
                    "transfer_date": transfer_date.isoformat()}
