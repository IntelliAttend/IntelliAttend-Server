"""Planning grid API — the blueprint layer of the ICOP planning core."""

import logging
from datetime import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.planning.grid_service import (
    GridInput,
    PeriodInput,
    PlanningGridError,
    PlanningGridService,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/planning/grids", tags=["Admin: Planning Grids"])


class GridCreate(BaseModel):
    code: str
    name: str
    scope_type: str = "institution"
    scope_id: str | None = None
    is_default: bool = False


class PeriodCreate(BaseModel):
    period_number: int
    label: str
    start_time: time
    end_time: time
    kind: str = "class"
    sort_order: int = 0


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


def _require_admin(ctx: AuthContext) -> None:
    # Permission-based, not legacy role-name based: institution_admin and
    # org_admin with CONFIG_UPDATE can manage planning grids (G-05/G-07).
    from app.core.rbac.permissions import Permission
    from app.core.rbac.policies import has_permission

    if not ctx.institution_id or not has_permission(ctx.role, Permission.CONFIG_UPDATE):
        raise HTTPException(status_code=403, detail="CONFIG_UPDATE permission required to edit planning grids")


def _bad(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("")
async def list_grids(ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))):
    factory = get_session_factory()
    async with factory() as session:
        return await PlanningGridService(session).list_grids(_tenant(ctx))


@router.post("", status_code=201)
async def create_grid(body: GridCreate, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))):
    _require_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PlanningGridService(session).create_grid(
                _tenant(ctx),
                GridInput(
                    code=body.code,
                    name=body.name,
                    scope_type=body.scope_type,
                    scope_id=body.scope_id,
                    is_default=body.is_default,
                ),
            )
        except (PlanningGridError, ValueError) as exc:
            raise _bad(exc) from exc


@router.put("/{grid_id}")
async def update_grid(
    grid_id: str, body: GridCreate, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))
):
    _require_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PlanningGridService(session).update_grid(
                _tenant(ctx),
                grid_id,
                GridInput(
                    code=body.code,
                    name=body.name,
                    scope_type=body.scope_type,
                    scope_id=body.scope_id,
                    is_default=body.is_default,
                ),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (PlanningGridError, ValueError) as exc:
            raise _bad(exc) from exc


@router.post("/{grid_id}/periods", status_code=201)
async def create_period(
    grid_id: str, body: PeriodCreate, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))
):
    _require_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PlanningGridService(session).create_period(
                _tenant(ctx),
                grid_id,
                PeriodInput(
                    period_number=body.period_number,
                    label=body.label,
                    start_time=body.start_time,
                    end_time=body.end_time,
                    kind=body.kind,
                    sort_order=body.sort_order,
                ),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (PlanningGridError, ValueError) as exc:
            raise _bad(exc) from exc


@router.put("/{grid_id}/periods/{period_id}")
async def update_period(
    grid_id: str,
    period_id: int,
    body: PeriodCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PlanningGridService(session).update_period(
                _tenant(ctx),
                grid_id,
                period_id,
                PeriodInput(
                    period_number=body.period_number,
                    label=body.label,
                    start_time=body.start_time,
                    end_time=body.end_time,
                    kind=body.kind,
                    sort_order=body.sort_order,
                ),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (PlanningGridError, ValueError) as exc:
            raise _bad(exc) from exc


@router.delete("/{grid_id}/periods/{period_id}")
async def delete_period(
    grid_id: str, period_id: int, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))
):
    _require_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            deleted = await PlanningGridService(session).delete_period(
                _tenant(ctx), grid_id, period_id
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="Planning period not found")
        return {"deleted": True}
