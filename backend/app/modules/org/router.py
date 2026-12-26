"""Group Executive Overview & cost-allocation APIs — read-only org engine."""

from __future__ import annotations

from datetime import date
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

router = APIRouter(prefix="/api/v1/org", tags=["Organization Overview"])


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
