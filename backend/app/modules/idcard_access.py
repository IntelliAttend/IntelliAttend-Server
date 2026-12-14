"""Stage 5 — ID Card Institution Admin access management.

Designation is descriptive metadata only. Only an explicit active admin row
grants access. All grants/revocations/delegations are audited and scoped to one
institution. Per-user DENY overrides any GRANT or persona default.
"""

from __future__ import annotations
from app.core.tenancy.repository import guard_fetch_or_none, scope_select

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session, get_session_factory
from app.core.tenancy.capabilities import Capability
from app.core.tenancy.capability_guard import resolve_user_capabilities
from app.models.idcard_user_access import IdcardInstitutionAdmin, IdcardUserCapability
from app.models.institution import Institution
from app.models.user import User
from app.modules.idcard_platform import router as idcard_platform_router
from app.modules.idcard_platform import service as idcard_service

platform_router = APIRouter(prefix="/api/v1/platform/id-cards/access", tags=["Platform: ID Card Access"])
tenant_router = APIRouter(prefix="/api/v1/id-cards/access", tags=["ID Card Access"])

_ELIGIBLE_ROLES = {"admin", "principal", "hod", "dean", "faculty", "registrar"}


class GrantAdminRequest(BaseModel):
    institution_id: str
    user_id: str
    scope: str = Field(default="INSTITUTION", pattern=r"^(INSTITUTION|DEPARTMENT)$")
    department_id: str | None = None
    designation: str | None = None
    reason: str = Field(min_length=3, max_length=200)


class RevokeRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


class DelegateRequest(BaseModel):
    user_id: str
    capability: str
    allowed: bool
    reason: str = Field(min_length=3, max_length=200)


def _view(row: IdcardInstitutionAdmin) -> dict[str, Any]:
    return {
        "id": row.id, "institution_id": row.institution_id, "user_id": row.user_id,
        "scope": row.scope, "department_id": row.department_id,
        "designation": row.designation, "status": row.status,
        "granted_by": row.granted_by, "reason": row.reason,
        "granted_at": row.granted_at.isoformat() if row.granted_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
    }


async def _user(session: AsyncSession, institution_id: str, user_id: str) -> User:
    user = (
        await session.execute(
            select(User).where(User.id == user_id, User.institution_id == institution_id)
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})
    return user


async def _audit(session, ctx, action: str, target_id: str | None, detail: dict[str, Any]) -> None:
    await idcard_service.record_audit(
        session, ctx=ctx, action=action,
        target_type="idcard_institution_admin", target_id=target_id, detail=detail,
    )


# ------------------------------------------------------------ platform surface
@platform_router.get("/admins")
async def platform_list_admins(
    institution_id: str,
    _guard: tuple[AuthContext, AsyncSession] = Depends(idcard_platform_router._guard),
):
    _ctx, session = _guard
    rows = (
        await session.execute(
            select(IdcardInstitutionAdmin).where(
                IdcardInstitutionAdmin.institution_id == institution_id
            ).order_by(IdcardInstitutionAdmin.granted_at.desc())
        )
    ).scalars().all()
    return [_view(row) for row in rows]


@platform_router.get("/users")
async def platform_list_users(
    institution_id: str,
    _guard: tuple[AuthContext, AsyncSession] = Depends(idcard_platform_router._guard),
):
    """Minimal admin-eligible identity projection — no student/staff records."""
    _ctx, session = _guard
    if await session.get(Institution, institution_id) is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    rows = (
        await session.execute(
            select(User.id, User.email, User.name, User.role, User.department_id)
            .where(
                User.institution_id == institution_id,
                User.role.in_(_ELIGIBLE_ROLES), User.is_active.is_(True),
            )
            .order_by(User.role, User.email)
        )
    ).all()
    return [
        {"id": r.id, "email": r.email, "name": r.name, "role": r.role, "department_id": r.department_id}
        for r in rows
    ]


@platform_router.post("/admins", status_code=201)
async def platform_grant_admin(
    payload: GrantAdminRequest,
    guard: tuple[AuthContext, AsyncSession] = Depends(idcard_platform_router._guard),
):
    ctx, session = guard
    await _user(session, payload.institution_id, payload.user_id)
    scope = payload.scope
    if not payload.department_id:
        # HOD/Dean without a department id is institution-level by decision.
        scope = "INSTITUTION"
    elif scope != "DEPARTMENT":
        scope = "DEPARTMENT"
    row = (
        await session.execute(
            select(IdcardInstitutionAdmin).where(
                IdcardInstitutionAdmin.institution_id == payload.institution_id,
                IdcardInstitutionAdmin.user_id == payload.user_id,
            )
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if row is None:
        row = IdcardInstitutionAdmin(
            id=f"ica_{uuid.uuid4().hex[:24]}",
            institution_id=payload.institution_id, user_id=payload.user_id,
            scope=scope, department_id=payload.department_id if scope == "DEPARTMENT" else None,
            designation=payload.designation, status="ACTIVE",
            granted_by=ctx.user_id, reason=payload.reason, granted_at=now,
        )
        session.add(row)
    else:
        row.status = "ACTIVE"
        row.scope = scope
        row.department_id = payload.department_id if scope == "DEPARTMENT" else None
        row.designation = payload.designation
        row.granted_by = ctx.user_id
        row.reason = payload.reason
        row.granted_at = now
        row.revoked_at = None
    await _audit(session, ctx, "ID_CARD_ADMIN_GRANTED", row.id, {
        "institution_id": payload.institution_id, "user_id": payload.user_id,
        "scope": scope, "reason": payload.reason,
    })
    await session.commit()
    return _view(row)


@platform_router.post("/admins/{admin_id}/revoke")
async def platform_revoke_admin(
    admin_id: str, payload: RevokeRequest,
    guard: tuple[AuthContext, AsyncSession] = Depends(idcard_platform_router._guard),
):
    ctx, session = guard
    row = await guard_fetch_or_none(session.get(IdcardInstitutionAdmin, admin_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "ADMIN_NOT_FOUND"})
    row.status = "REVOKED"
    row.revoked_at = datetime.now(UTC)
    await _audit(session, ctx, "ID_CARD_ADMIN_REVOKED", row.id, {
        "institution_id": row.institution_id, "user_id": row.user_id, "reason": payload.reason,
    })
    await session.commit()
    return _view(row)


# ------------------------------------------------------------- tenant surface
async def _active_admin(ctx: AuthContext = Depends(authorize())) -> AuthContext:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(
                select(IdcardInstitutionAdmin).where(
                    IdcardInstitutionAdmin.institution_id == ctx.institution_id,
                    IdcardInstitutionAdmin.user_id == ctx.user_id,
                    IdcardInstitutionAdmin.status == "ACTIVE",
                )
            )
        ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=403, detail={"error_code": "ID_CARD_ADMIN_REQUIRED"})
    return ctx


@tenant_router.get("/admins")
async def tenant_list_admins(
    ctx: AuthContext = Depends(_active_admin),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        await session.execute(
            select(IdcardInstitutionAdmin).where(
                IdcardInstitutionAdmin.institution_id == ctx.institution_id
            ).order_by(IdcardInstitutionAdmin.granted_at.desc())
        )
    ).scalars().all()
    return [_view(row) for row in rows]


@tenant_router.get("/capabilities")
async def tenant_list_capabilities(
    user_id: str,
    ctx: AuthContext = Depends(_active_admin),
    session: AsyncSession = Depends(get_session),
):
    await _user(session, ctx.institution_id, user_id)
    user = await guard_fetch_or_none(session.get(User, user_id))
    effective = await resolve_user_capabilities(
        session, ctx.institution_id, user_id, user.role
    )
    overlays = {
        row.capability: row.effect
        for row in (
            await session.execute(
                select(IdcardUserCapability).where(
                    IdcardUserCapability.institution_id == ctx.institution_id,
                    IdcardUserCapability.user_id == user_id,
                )
            )
        ).scalars().all()
    }
    return {
        "user_id": user_id,
        "capabilities": sorted(c.value for c in effective),
        "overrides": overlays,
    }


@tenant_router.put("/delegate")
async def tenant_delegate(
    payload: DelegateRequest,
    ctx: AuthContext = Depends(_active_admin),
    session: AsyncSession = Depends(get_session),
):
    await _user(session, ctx.institution_id, payload.user_id)
    try:
        capability = Capability(payload.capability)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_CAPABILITY"}) from exc

    possessed = await resolve_user_capabilities(
        session, ctx.institution_id, ctx.user_id, ctx.role
    )
    if capability not in possessed:
        raise HTTPException(
            status_code=403, detail={"error_code": "CANNOT_DELEGATE_UNHELD_CAPABILITY"}
        )

    row = await guard_fetch_or_none(session.get(
        IdcardUserCapability, (ctx.institution_id, payload.user_id, capability.value)
    ))
    now = datetime.now(UTC)
    if row is None:
        row = IdcardUserCapability(
            institution_id=ctx.institution_id, user_id=payload.user_id,
            capability=capability.value, effect="GRANT" if payload.allowed else "DENY",
            granted_by=ctx.user_id, reason=payload.reason,
            created_at=now, updated_at=now,
        )
        session.add(row)
    else:
        row.effect = "GRANT" if payload.allowed else "DENY"
        row.granted_by = ctx.user_id
        row.reason = payload.reason
        row.updated_at = now
    await _audit(session, ctx, "ID_CARD_CAPABILITY_DELEGATED", payload.user_id, {
        "capability": capability.value, "allowed": payload.allowed, "reason": payload.reason,
    })
    await session.commit()
    return {"user_id": payload.user_id, "capability": capability.value, "allowed": payload.allowed}
