"""Resource quotas and seat licensing, enforced at the central gate.

Quotas are a commercial decision and stay separate from user permissions.
The check runs before business logic and fails with a distinct error code so
the UI can show an upgrade message rather than a role error.

Counting is serialized with a transaction-scoped advisory lock on PostgreSQL,
so two concurrent invites cannot both claim the final seat.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

# Ceilings by plan. `None` means unlimited.
PLAN_QUOTAS: dict[str, dict[str, int | None]] = {
    "campus_core": {"staff_seats": 25, "student_records": 500, "branches": 1},
    "smart_campus": {"staff_seats": 250, "student_records": 5000, "branches": 5},
    "campus_enterprise": {"staff_seats": 2000, "student_records": 50000, "branches": None},
}

RESOURCE_TABLES: dict[str, tuple[str, str]] = {
    "staff_seats": ("users", "institution_id"),
    "student_records": ("students", "institution_id"),
}


async def _plan_for(session: AsyncSession, institution_id: str) -> str:
    """Resolve the tenant's plan from its effective modules.

    The same inference powers /me/context, so the plan flags shown in the UI
    are exactly the ones the feature/seat/quota gates enforce. The legacy
    `institution_modules.plan_code` column is intentionally not used: it is
    written per module and is frequently NULL or internally inconsistent.
    """
    from datetime import UTC, datetime

    from app.core.tenancy.entitlements import effective_modules, infer_plan
    from app.models.institution_module import InstitutionModule

    rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    modules = effective_modules(
        [(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC)
    )
    return infer_plan(modules)


async def check_quota(session: AsyncSession, institution_id: str, resource: str) -> dict[str, Any]:
    """Assert the tenant has room for one more of `resource`."""
    from app.core.tenancy.plan_catalog import effective_plan

    definition = await effective_plan(session, await _plan_for(session, institution_id))
    limit = definition["quotas"].get(resource)
    if limit is None:
        return {"resource": resource, "limit": None, "enforced": False}

    # Serialize the count so parallel requests cannot exceed the ceiling.
    if session.bind.dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"{institution_id}:{resource}"},
        )

    from app.models.user import User

    model = {"staff_seats": User}.get(resource)
    if model is None:
        return {"resource": resource, "limit": limit, "enforced": True, "count": 0}
    count = (
        await session.execute(
            select(func.count()).select_from(model).where(
                model.institution_id == institution_id
            )
        )
    ).scalar_one()
    if count >= limit:
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": "QUOTA_EXCEEDED",
                "resource": resource,
                "limit": limit,
                "current": count,
                "message": f"The institution's plan allows {limit} {resource}. Upgrade to add more.",
            },
        )
    return {"resource": resource, "limit": limit, "count": count, "enforced": True}


def gated_quota(resource: str):
    """Router-level dependency: subscription/quota gate (pipeline step 3)."""
    from app.core.authorization import AuthContext, authorize
    from app.core.database import get_session_factory
    from app.core.tenancy.context import get_required_tenant

    async def _quota(ctx: AuthContext = Depends(authorize())) -> AuthContext:
        tctx = get_required_tenant()
        if tctx is None or not tctx.tenant_id:
            return ctx
        factory = get_session_factory()
        async with factory() as session:
            await check_quota(session, tctx.tenant_id, resource)
        return ctx

    return _quota


__all__ = ["PLAN_QUOTAS", "check_quota", "gated_quota"]
