from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.scoped import request_scope, scoped_section_ids
from app.modules.sessions.service import SessionService

router = APIRouter(prefix="/v2/admin/sessions", tags=["Admin: Sessions"])


class AttendanceUpdateItem(BaseModel):
    student_id: str = Field(min_length=1)
    status: str = Field(pattern="^(present|absent)$")


class AttendanceUpdateRequest(BaseModel):
    attendance: list[AttendanceUpdateItem]


@router.get("")
async def list_sessions(
    request: Request,
    limit: int = Query(100, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    status_filter: str | None = Query(None, alias="status"),
    section_id: str | None = Query(None),
    date_from: str | None = Query(None, alias="date_from"),
    date_to: str | None = Query(None, alias="date_to"),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
        section_ids = await scoped_section_ids(session, ctx.institution_id, resource_ids)
    return await SessionService.list_sessions(
        limit=limit,
        offset=offset,
        status_filter=status_filter,
        section_id=section_id,
        date_from=date_from,
        date_to=date_to,
        section_ids=section_ids,
    )


@router.get("/active")
async def list_active_sessions(
    ctx: AuthContext = Depends(authorize()),
):
    return await SessionService.list_active_sessions()


@router.get("/{session_id}")
async def get_session_detail(
    session_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    return await SessionService.get_session_detail(session_id, ctx)


@router.put("/{session_id}/attendance")
async def update_session_attendance(
    session_id: str,
    body: AttendanceUpdateRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """Edit attendance for a session. Admin can edit any session; faculty only their own."""
    return await SessionService.update_session_attendance(
        session_id,
        [item.model_dump() for item in body.attendance],
        ctx,
    )
