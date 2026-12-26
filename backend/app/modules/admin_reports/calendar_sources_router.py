"""Calendar source API — coloured, toggleable calendars."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.academic.calendar_admin_service import CalendarAdminService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/calendar/sources", tags=["Admin: Calendar Sources"])


class SourceUpdate(BaseModel):
    color: str | None = None
    visible_by_default: bool | None = None
    is_active: bool | None = None


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


def _require_admin(ctx: AuthContext) -> None:
    if (getattr(ctx, "role", "") or "").lower() != "admin":
        raise HTTPException(status_code=403, detail="Only an administrator may edit calendar sources")


@router.get("")
async def list_sources(ctx: AuthContext = Depends(authorize())):
    factory = get_session_factory()
    async with factory() as session:
        return await CalendarAdminService(session).list_sources(_tenant(ctx))


@router.put("/{code}")
async def update_source(
    code: str,
    body: SourceUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        service = CalendarAdminService(session)
        try:
            return await service.update_source(
                _tenant(ctx),
                code,
                color=body.color,
                visible_by_default=body.visible_by_default,
                is_active=body.is_active,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
