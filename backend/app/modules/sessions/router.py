from fastapi import APIRouter, Depends, Query

from app.core.authorization import AuthContext, authorize
from app.modules.sessions.service import SessionService

router = APIRouter(prefix="/v2/admin/sessions", tags=["Admin: Sessions"])


@router.get("")
async def list_sessions(
    limit: int = Query(100, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    status_filter: str | None = Query(None, alias="status"),
    ctx: AuthContext = Depends(authorize()),
):
    return await SessionService.list_sessions(
        limit=limit, offset=offset, status_filter=status_filter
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
    return await SessionService.get_session_detail(session_id)
