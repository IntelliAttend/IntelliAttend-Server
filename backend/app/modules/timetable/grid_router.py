"""Period grid administration.

The grid is the shared daily time structure; timetable versions reference it.
Writes require ``timetable:publish``, reads ``timetable:view``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.repository import scope_select
from app.models.period_grid import Period, PeriodGrid

router = APIRouter(prefix="/v2/admin/period-grids", tags=["Admin: Period Grids"])


class GridCreate(BaseModel):
    code: str
    name: str
    scope_type: str = "institution"
    scope_id: str | None = None
    is_default: bool = False


class PeriodInput(BaseModel):
    period_number: int
    label: str
    start_time: str
    end_time: str
    kind: str = "class"
    sort_order: int = 0


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


def _period_dict(period: Period) -> dict:
    return {
        "id": period.id,
        "period_number": period.period_number,
        "label": period.label,
        "start_time": period.start_time.strftime("%H:%M"),
        "end_time": period.end_time.strftime("%H:%M"),
        "kind": period.kind,
        "sort_order": period.sort_order,
    }


@router.get("")
async def list_grids(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                scope_select(select(PeriodGrid), PeriodGrid).order_by(PeriodGrid.code)
            )
        ).scalars().all()
        return [
            {
                "id": row.id,
                "code": row.code,
                "name": row.name,
                "scope_type": row.scope_type,
                "scope_id": row.scope_id,
                "is_default": row.is_default,
            }
            for row in rows
        ]


@router.post("", status_code=201)
async def create_grid(
    body: GridCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH])),
):
    factory = get_session_factory()
    async with factory() as session:
        grid = PeriodGrid(
            id=f"pg_{uuid.uuid4().hex[:12]}",
            institution_id=_tenant(ctx),
            code=body.code,
            name=body.name,
            scope_type=body.scope_type,
            scope_id=body.scope_id,
            is_default=body.is_default,
            source="configured",
        )
        session.add(grid)
        await session.commit()
        return {"id": grid.id}


@router.get("/{grid_id}/periods")
async def list_periods(
    grid_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        grid = await session.scalar(
            scope_select(select(PeriodGrid), PeriodGrid).where(PeriodGrid.id == grid_id)
        )
        if grid is None:
            raise HTTPException(status_code=404, detail="Grid not found")
        rows = (
            await session.execute(
                select(Period)
                .where(Period.grid_id == grid_id)
                .order_by(Period.sort_order, Period.start_time)
            )
        ).scalars().all()
        return [_period_dict(row) for row in rows]


@router.put("/{grid_id}/periods")
async def replace_periods(
    grid_id: str,
    body: list[PeriodInput],
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH])),
):
    factory = get_session_factory()
    async with factory() as session:
        grid = await session.scalar(
            scope_select(select(PeriodGrid), PeriodGrid).where(PeriodGrid.id == grid_id)
        )
        if grid is None:
            raise HTTPException(status_code=404, detail="Grid not found")

        existing = {
            row.period_number: row
            for row in (
                await session.execute(select(Period).where(Period.grid_id == grid_id))
            ).scalars().all()
        }
        seen: set[int] = set()
        for item in body:
            start = time.fromisoformat(item.start_time)
            end = time.fromisoformat(item.end_time)
            if start >= end:
                raise HTTPException(
                    status_code=400,
                    detail=f"Period {item.period_number}: start must precede end",
                )
            if item.period_number in seen:
                raise HTTPException(
                    status_code=400,
                    detail=f"Duplicate period number {item.period_number}",
                )
            seen.add(item.period_number)
            row = existing.pop(item.period_number, None)
            if row is None:
                session.add(
                    Period(
                        grid_id=grid_id,
                        period_number=item.period_number,
                        label=item.label,
                        start_time=start,
                        end_time=end,
                        kind=item.kind,
                        sort_order=item.sort_order,
                    )
                )
            else:
                row.label = item.label
                row.start_time = start
                row.end_time = end
                row.kind = item.kind
                row.sort_order = item.sort_order
                row.updated_at = datetime.now()
        for row in existing.values():
            await session.delete(row)
        await session.commit()
        return {"updated": len(seen), "removed": len(existing)}
