"""Campus API - physical sites of the tenant institution.

  GET  /api/v1/campuses            list campuses (tenant-scoped)
  POST /api/v1/campuses            create a campus
  POST /api/v1/campuses/{id}/deactivate   soft-disable, never delete
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.campus_service import CampusError, CampusService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/campuses", tags=["Campuses"])


class CampusCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=150)
    id: str | None = Field(None, max_length=50, description="Optional id to match legacy data.")


@router.get("")
async def list_campuses(
    active_only: bool = True,
    # Any authenticated user may list their own accessible campuses (the
    # header branch switcher reads this); the list is narrowed to assigned
    # campuses inside CampusService for branch-scoped roles.
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await CampusService.list_campuses(session, active_only=active_only)}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_campus(
    body: CampusCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.DEPARTMENT_CREATE])),
):
    try:
        return await CampusService.create(
            code=body.code, name=body.name, campus_id=body.id
        )
    except CampusError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{campus_id}/deactivate")
async def deactivate_campus(
    campus_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.DEPARTMENT_UPDATE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CampusService.deactivate(session, campus_id)
        except CampusError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
