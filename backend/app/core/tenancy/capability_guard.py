"""FastAPI dependency that enforces a resolved capability (P7).

Routes gate on ``idcard.issue`` / ``rfid.assign`` — never on a role name. The
resolution is identical to ``me/capabilities``: template defaults ∩ bought
modules, then per-persona overrides. Fail closed on a missing tenant.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, status
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.capabilities import Capability, resolve_capabilities
from app.core.tenancy.entitlements import effective_modules


def require_capability(capability: Capability) -> Callable:
    """Return a dependency that allows the request only with `capability`."""

    async def _guard(ctx: AuthContext = Depends(authorize())) -> AuthContext:
        if not ctx.institution_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "TENANT_MISMATCH"},
            )

        from app.models.institution_module import InstitutionModule
        from app.models.role_capability import RoleCapability

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(
                        InstitutionModule.module_code,
                        InstitutionModule.enabled,
                        InstitutionModule.expires_at,
                    ).where(InstitutionModule.institution_id == ctx.institution_id)
                )
            ).all()
            modules = effective_modules(
                [(code, bool(enabled), expires) for code, enabled, expires in rows],
                now=datetime.now(UTC),
            )
            overrides = {
                row.capability: bool(row.allowed)
                for row in (
                    await session.execute(
                        select(RoleCapability).where(
                            RoleCapability.institution_id == ctx.institution_id,
                            RoleCapability.persona == ctx.role,
                        )
                    )
                ).scalars().all()
            }

        effective = resolve_capabilities(
            template="departmental", persona=ctx.role, modules=modules, overrides=overrides
        )
        if capability not in effective:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "CAPABILITY_DENIED",
                    "message": f"Missing capability {capability.value}",
                },
            )
        return ctx

    return _guard


__all__ = ["require_capability"]
