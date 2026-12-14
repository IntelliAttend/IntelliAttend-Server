"""Tenant-side approval/denial of platform support sessions.

Institution Admin only. No Super Admin can approve their own request, so there
is no self-granting of tenant access (no impersonation).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext
from app.core.database import get_session
from app.core.tenancy.capabilities import Capability
from app.core.tenancy.capability_guard import require_capability
from app.modules.platform import service as platform_service

router = APIRouter(prefix="/api/v1/support-sessions", tags=["Support Sessions"])


class ApproveRequest(BaseModel):
    minutes: int = Field(default=30, ge=1, le=120)
    reason: str = Field(min_length=3, max_length=200)


class DenyRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    return ctx.institution_id


@router.get("")
async def list_requests(
    ctx: AuthContext = Depends(require_capability(Capability.SETTINGS_EDIT)),
    session: AsyncSession = Depends(get_session),
):
    return await platform_service.list_tenant_sessions(session, institution_id=_tenant(ctx))


@router.post("/{session_id}/approve")
async def approve(
    session_id: str,
    payload: ApproveRequest,
    ctx: AuthContext = Depends(require_capability(Capability.SETTINGS_EDIT)),
    session: AsyncSession = Depends(get_session),
):
    result = await platform_service.approve_support(
        session, session_id=session_id, institution_id=_tenant(ctx),
        approved_by=ctx.user_id, minutes=payload.minutes
    )
    await platform_service.record_audit(
        session,
        actor_id=ctx.user_id,
        actor_email=getattr(ctx, "email", None),
        institution_id=_tenant(ctx),
        action="SUPPORT_APPROVED_BY_TENANT",
        detail={"session_id": session_id, "reason": payload.reason, "minutes": payload.minutes},
    )
    await session.commit()
    return result


@router.post("/{session_id}/deny")
async def deny(
    session_id: str,
    payload: DenyRequest,
    ctx: AuthContext = Depends(require_capability(Capability.SETTINGS_EDIT)),
    session: AsyncSession = Depends(get_session),
):
    result = await platform_service.deny_support(
        session, session_id=session_id, institution_id=_tenant(ctx),
        approved_by=ctx.user_id, reason=payload.reason
    )
    await session.commit()
    return result
