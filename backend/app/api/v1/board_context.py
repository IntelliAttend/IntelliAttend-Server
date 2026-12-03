"""Resolved board context API — the only board-facing day/schedule truth."""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.models.board_profile import BoardProfile
from app.services.board.board_context_service import BoardContextService

router = APIRouter(prefix="/api/v1/boards", tags=["SmartBoard Context"])


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


@router.get("/{board_id}/context")
async def get_board_context(
    board_id: str,
    response: Response,
    ctx: AuthContext = Depends(authorize()),
):
    if board_id != ctx.user_id:
        raise HTTPException(status_code=403, detail="BOARD_CONTEXT_OWNERSHIP_MISMATCH")
    tenant_id = _tenant(ctx)
    factory = get_session_factory()
    async with factory() as session:
        profile = await session.scalar(
            select(BoardProfile).where(
                BoardProfile.user_id == board_id,
                BoardProfile.institution_id == tenant_id,
                BoardProfile.status == "active",
            )
        )
        if profile is None:
            raise HTTPException(status_code=404, detail="Active board not found")
        context = await BoardContextService(session).resolve(
            tenant_id, board_id, profile.room_id
        )
    response.headers["ETag"] = context["etag"]
    return context
