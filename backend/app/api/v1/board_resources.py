"""Board-facing resource delivery.

The board never supplies a faculty id. The server resolves the faculty from
the active session in the board's room, so a file can only be shown by the
teacher who is actually teaching on that board.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.repository import scope_select
from app.models.board_profile import BoardProfile
from app.models.enrollment import TimetableSlot
from app.modules.resources.schemas import BoardVisibleItem
from app.modules.resources.service import ResourceService

router = APIRouter(prefix="/api/v1/boards/resources", tags=["SmartBoard Resources"])


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


async def _board_room(board_id: str, tenant_id: str) -> str:
    factory = get_session_factory()
    async with factory() as session:
        profile = await session.scalar(
            select(BoardProfile).where(
                BoardProfile.user_id == board_id,
                BoardProfile.institution_id == tenant_id,
                BoardProfile.status == "active",
            )
        )
    if profile is None or not profile.room_id:
        raise HTTPException(status_code=404, detail="Active board room not found")
    return profile.room_id


async def _resolve_faculty(board_id: str, room_id: str, tenant_id: str) -> str | None:
    """Resolve the faculty currently teaching in the board's room."""
    from app.core.redis import redis_client, tenant_key
    from app.services.runtime_state_store import ACTIVE_SESSIONS_SET

    if redis_client:
        try:
            active_ids = await redis_client.smembers(
                tenant_key(ACTIVE_SESSIONS_SET)
            )  # type: ignore
            for sid in active_ids:
                sid_str = sid.decode() if isinstance(sid, bytes) else sid
                data = await redis_client.hgetall(f"session:{sid_str}")  # type: ignore
                if not data:
                    continue
                raw_room = data.get(b"room_id") or data.get("room_id")
                raw_faculty = data.get(b"faculty_id") or data.get("faculty_id")
                room = raw_room.decode() if isinstance(raw_room, bytes) else raw_room
                faculty = (
                    raw_faculty.decode() if isinstance(raw_faculty, bytes) else raw_faculty
                )
                if room == room_id and faculty:
                    return str(faculty)
        except Exception:  # pragma: no cover - Redis outage
            pass

    now = datetime.now(UTC)
    current_time = now.strftime("%H:%M:%S")
    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(TimetableSlot), TimetableSlot).where(
            TimetableSlot.room_id == room_id,
            TimetableSlot.day_of_week == now.isoweekday(),
        )
        slots = (await session.execute(stmt)).scalars().all()
        for slot in slots:
            if slot.start_time <= current_time <= slot.end_time and slot.faculty_id:
                return slot.faculty_id
    return None


async def _current_faculty(ctx: AuthContext) -> str:
    tenant_id = _tenant(ctx)
    board_id = ctx.user_id
    room_id = await _board_room(board_id, tenant_id)
    faculty_id = await _resolve_faculty(board_id, room_id, tenant_id)
    if faculty_id is None:
        raise HTTPException(status_code=409, detail="NO_ACTIVE_FACULTY")
    return faculty_id


@router.get("/visible", response_model=list[BoardVisibleItem])
async def board_visible_resources(
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.RESOURCE_BOARD_VIEW])
    ),
):
    faculty_id = await _current_faculty(ctx)
    items = await ResourceService.board_visible_resources(
        institution_id=_tenant(ctx),
        faculty_id=faculty_id,
        permissions=frozenset(ctx.permissions),
    )
    return [BoardVisibleItem(**item) for item in items]


@router.get("/{resource_id}/url")
async def board_resource_url(
    resource_id: str,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.RESOURCE_BOARD_VIEW])
    ),
) -> dict[str, Any]:
    faculty_id = await _current_faculty(ctx)
    result = await ResourceService.get_presigned_url(resource_id, faculty_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error"))
    return result
