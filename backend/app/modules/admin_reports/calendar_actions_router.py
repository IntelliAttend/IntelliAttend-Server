"""Calendar action administration and due-action API."""

import logging
from datetime import date, time

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import get_tenant_context
from app.core.timekernel.actions import CALENDAR_ACTIONS
from app.services.academic.calendar_action_service import (
    CalendarActionError,
    CalendarActionInput,
    CalendarActionService,
    assert_action_authority,
)
from app.services.academic.calendar_admin_service import CalendarAdminService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/calendar/actions", tags=["Admin: Calendar Actions"])


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


def _parse_time(value: str | None) -> time | None:
    if not value:
        return None
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise CalendarActionError("trigger_time must be HH:MM") from exc


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CalendarActionError("trigger_date must be YYYY-MM-DD") from exc


def _input(payload: dict) -> CalendarActionInput:
    return CalendarActionInput(
        name=str(payload.get("name", "")),
        action_type=str(payload.get("action_type", "")),
        module_code=str(payload.get("module_code", "")),
        trigger_type=str(payload.get("trigger_type", "time")),
        trigger_date=_date(payload.get("trigger_date")),
        trigger_time=_parse_time(payload.get("trigger_time")),
        source_code=payload.get("source_code"),
        scope_type=str(payload.get("scope_type", "institution")),
        scope_id=payload.get("scope_id"),
        conditions=payload.get("conditions") or {},
        payload=payload.get("payload") or {},
        enabled=bool(payload.get("enabled", True)),
        status=str(payload.get("status", "published")),
    )


def _enabled_modules() -> set[str] | None:
    ctx = get_tenant_context()
    if ctx is None:
        return None
    return {module.value if hasattr(module, "value") else str(module) for module in ctx.modules}


@router.get("/registry")
async def action_registry(ctx: AuthContext = Depends(authorize())):
    """Available action types — the UI renders from this, not local constants."""
    return [
        {
            "code": spec.code,
            "label": spec.label,
            "module": spec.module,
            "description": spec.description,
            "authority_roles": sorted(spec.authority_roles),
        }
        for spec in CALENDAR_ACTIONS.values()
    ]


@router.get("")
async def list_actions(ctx: AuthContext = Depends(authorize())):
    factory = get_session_factory()
    async with factory() as session:
        return await CalendarActionService(session).list(_tenant(ctx))


@router.get("/due")
async def due_actions(
    day: date = Query(..., description="YYYY-MM-DD"),
    at_time: str = Query(..., description="HH:MM tenant-local"),
    ctx: AuthContext = Depends(authorize()),
):
    try:
        parsed = _parse_time(at_time)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    factory = get_session_factory()
    async with factory() as session:
        profile = await CalendarAdminService(session).day_profile(_tenant(ctx), day)
        return await CalendarActionService(session).due(
            _tenant(ctx), day, parsed or time(0, 0), profile, _enabled_modules()
        )


@router.post("", status_code=201)
async def create_action(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))):
    data = _input(body)
    try:
        assert_action_authority(ctx, data.action_type)
        data.validate()
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=403 if isinstance(exc, PermissionError) else 400, detail=str(exc)) from exc
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CalendarActionService(session).create(_tenant(ctx), data, ctx.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{action_id}")
async def update_action(action_id: int, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))):
    data = _input(body)
    try:
        assert_action_authority(ctx, data.action_type)
        data.validate()
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=403 if isinstance(exc, PermissionError) else 400, detail=str(exc)) from exc
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CalendarActionService(session).update(
                _tenant(ctx), action_id, data, ctx.user_id
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{action_id}/dispatch")
async def dispatch_action(
    action_id: int,
    day: date = Query(..., description="YYYY-MM-DD"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CalendarActionService(session).dispatch(_tenant(ctx), action_id, day)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{action_id}")
async def delete_action(action_id: int, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))):
    factory = get_session_factory()
    async with factory() as session:
        if not await CalendarActionService(session).delete(_tenant(ctx), action_id):
            raise HTTPException(status_code=404, detail="Calendar action not found")
        return {"deleted": True}
