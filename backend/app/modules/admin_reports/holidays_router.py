"""
Admin calendar router — authority-driven holiday declarations.

The old surface could only add an unnamed, single-day, institution-level
holiday. This one lets an authorised academic administrator decide the reason,
duration (one or many days), full vs half day, scope and substitution rule.
Reads remain open to authenticated users; writes require authority.
"""

import logging
from datetime import date, time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.academic.calendar_admin_service import (
    CalendarAdminService,
    CalendarConflictError,
    CalendarDeclarationInput,
    assert_authority,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/holidays", tags=["Admin: Holidays"])


class HolidayCreate(BaseModel):
    """One declaration. ``date`` is the inclusive start of an optional range."""

    date: date
    end_date: date | None = None
    name: str
    category_code: str = "holiday"  # holiday | working | exam | academic_plan | event
    kind: str | None = None  # legacy alias used by older clients
    payload: dict | None = None  # typed per category, validated by the registry
    reason_code: str | None = None
    notes: str | None = None
    follows_day: int | None = None  # 1=Mon..7=Sun substitution rule
    scope_type: str = "institution"
    scope_id: str | None = None
    is_half_day: bool = False
    half_day_part: str | None = None  # first | second — which half is OFF
    half_day_boundary_time: str | None = None  # HH:MM

    def category(self) -> str:
        """New clients send category_code; older ones send kind."""
        if self.category_code != "holiday":
            return self.category_code
        return self.kind or "holiday"

    def to_declaration(self) -> CalendarDeclarationInput:
        boundary: time | None = None
        if self.half_day_boundary_time:
            try:
                boundary = time.fromisoformat(self.half_day_boundary_time)
            except ValueError as exc:
                raise ValueError("half_day_boundary_time must be HH:MM") from exc
        return CalendarDeclarationInput(
            name=self.name,
            start_date=self.date,
            end_date=self.end_date,
            category_code=self.category(),
            reason_code=self.reason_code,
            notes=self.notes,
            follows_day=self.follows_day,
            scope_type=self.scope_type,
            scope_id=self.scope_id,
            is_half_day=self.is_half_day,
            half_day_part=self.half_day_part,
            half_day_boundary_time=boundary,
            payload=self.payload,
        )


class HolidayBulkCreate(BaseModel):
    holidays: list[HolidayCreate]


def _authorize(ctx: AuthContext, body: HolidayCreate) -> None:
    try:
        assert_authority(ctx, body.category(), body.scope_type, body.scope_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


def _validation_error(exc: ValueError, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail=str(exc))


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


@router.get("/day")
async def get_day_properties(
    day: date = Query(..., description="YYYY-MM-DD"),
    ctx: AuthContext = Depends(authorize()),
):
    """Resolved properties of one date for the admin calendar day panel."""
    factory = get_session_factory()
    async with factory() as session:
        return await CalendarAdminService(session).day_profile(_tenant(ctx), day)


@router.get("")
async def list_holidays(
    year: int | None = Query(None, description="Filter by start year"),
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
    category_code: str | None = Query(None, description="Filter by category"),
    ctx: AuthContext = Depends(authorize()),
):
    """List calendar declarations for the current institution (all categories)."""
    factory = get_session_factory()
    async with factory() as session:
        service = CalendarAdminService(session)
        return await service.list(_tenant(ctx), year, from_date, to_date, category_code)


@router.post("", status_code=201)
async def create_holiday(
    body: HolidayCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Declare a holiday / working day / exam day with full metadata."""
    _authorize(ctx, body)
    try:
        declaration = body.to_declaration()
    except ValueError as exc:
        raise _validation_error(exc) from exc

    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CalendarAdminService(session).create(
                _tenant(ctx), declaration, ctx.user_id
            )
        except CalendarConflictError as exc:
            raise _validation_error(exc, 409) from exc
        except ValueError as exc:
            raise _validation_error(exc) from exc


@router.put("/{day_id}")
async def update_holiday(
    day_id: int,
    body: HolidayCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Edit an existing declaration (authority scoped)."""
    _authorize(ctx, body)
    try:
        declaration = body.to_declaration()
    except ValueError as exc:
        raise _validation_error(exc) from exc

    factory = get_session_factory()
    async with factory() as session:
        service = CalendarAdminService(session)
        if await service.get(_tenant(ctx), day_id) is None:
            raise HTTPException(status_code=404, detail="Calendar day not found")
        try:
            return await service.update(_tenant(ctx), day_id, declaration, ctx.user_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except CalendarConflictError as exc:
            raise _validation_error(exc, 409) from exc
        except ValueError as exc:
            raise _validation_error(exc) from exc


@router.post("/bulk")
async def create_holidays_bulk(
    body: HolidayBulkCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Declare multiple days; invalid or conflicting items are reported, not fatal."""
    factory = get_session_factory()
    created: list[dict] = []
    skipped: list[dict] = []
    async with factory() as session:
        service = CalendarAdminService(session)
        for item in body.holidays:
            try:
                _authorize(ctx, item)
                declaration = item.to_declaration()
                created.append(
                    await service.create(_tenant(ctx), declaration, ctx.user_id)
                )
            except (PermissionError, ValueError, CalendarConflictError) as exc:
                skipped.append(
                    {"date": item.date.isoformat(), "reason": str(exc)}
                )
    return {"created": len(created), "skipped": len(skipped), "details": skipped}


@router.delete("/{day_id}")
async def delete_holiday(
    day_id: int,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Remove a declaration (authority scoped)."""
    factory = get_session_factory()
    async with factory() as session:
        service = CalendarAdminService(session)
        existing = await service.get(_tenant(ctx), day_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Calendar day not found")
        try:
            assert_authority(
                ctx,
                existing["category_code"],
                existing["scope_type"],
                existing["scope_id"],
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        await service.delete(_tenant(ctx), day_id)
        return {"deleted": True}
