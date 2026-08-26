from fastapi import APIRouter, Depends, Query

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.sessions.service import SessionService

router = APIRouter(prefix="/v2/admin/sessions", tags=["Admin: Sessions"])


@router.get("")
async def list_sessions(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status_filter: str | None = Query(None, alias="status"),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra", "security"],
            required_scopes=["sessions:read"],
            min_clearance=1,
        )
    ),
):
    return await SessionService.list_sessions(
        limit=limit, offset=offset, status_filter=status_filter
    )


@router.get("/active")
async def list_active_sessions(
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra", "security"],
            required_scopes=["sessions:read"],
            min_clearance=1,
        )
    ),
):
    return await SessionService.list_active_sessions()


@router.get("/{session_id}")
async def get_session_detail(
    session_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra", "security"],
            required_scopes=["sessions:read"],
            min_clearance=1,
        )
    ),
):
    return await SessionService.get_session_detail(session_id)
