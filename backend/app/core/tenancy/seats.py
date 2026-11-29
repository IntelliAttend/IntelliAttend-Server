"""Seat-based module licensing gate.

A plan flag turns seat licensing on. When on, the named module's protected
actions require an explicit seat assignment for the acting user. The platform
operator is exempt; this is a commercial control, not an RBAC role check.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory


def gated_module_seat(module_code: str):
    async def _seat(
        request: Request, ctx: AuthContext = Depends(authorize())
    ) -> AuthContext:
        if ctx.role == "super_admin":
            return ctx
        from sqlalchemy import select

        from app.core.tenancy.context import get_required_tenant
        from app.core.tenancy.plan_catalog import effective_plan
        from app.core.tenancy.quotas import _plan_for
        from app.models.module_seat import ModuleSeat

        tctx = get_required_tenant()
        if tctx is None or not tctx.tenant_id:
            return ctx
        factory = get_session_factory()
        async with factory() as session:
            plan = await effective_plan(session, await _plan_for(session, tctx.tenant_id))
            if not plan["feature_flags"].get("seat_licensing", False):
                return ctx
            seat = (
                await session.execute(
                    select(ModuleSeat).where(
                        ModuleSeat.institution_id == tctx.tenant_id,
                        ModuleSeat.user_id == ctx.user_id,
                        ModuleSeat.module_code == module_code,
                    )
                )
            ).scalar_one_or_none()
        if seat is None:
            raise HTTPException(
                status_code=403,
                detail={
                    "error_code": "SEAT_NOT_LICENSED",
                    "module": module_code,
                    "message": "This action needs an assigned module seat.",
                },
            )
        return ctx

    return _seat


__all__ = ["gated_module_seat"]
