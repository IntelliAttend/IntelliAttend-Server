"""Capability gate for the new module routes.

Modules are gated at ``include_router`` time (commercial entitlement).
Capabilities are checked per operation (what this person may do), and the
resolved scope travels with the request so the service layer can filter rows.
"""

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status

from app.core.authorization import AuthContext, authorize
from app.core.tenancy.capabilities import Capability
from app.modules.access.service import AccessService

_LEGACY_PERSONA = {
    "admin": "admin",
    "principal": "principal",
    "hod": "hod",
    "faculty": "faculty",
    "student": "student",
    "watchman": "watchman",
}


@dataclass(frozen=True)
class ContextualAccess:
    tenant_id: str
    user_id: str
    persona: str
    capabilities: frozenset[Capability]
    hostel_id: str | None = None
    stock_location_id: str | None = None


def require_capability(capability: Capability) -> Callable:
    """Fail closed unless the signed-in person holds ``capability``.

    The active contextual assignment (one role + scope per email) wins over
    ``users.role``; users without one keep the legacy persona during rollout.
    """

    async def dependency(ctx: AuthContext = Depends(authorize())) -> ContextualAccess:
        if not ctx.institution_id:
            raise HTTPException(status_code=403, detail={"error_code": "TENANT_REQUIRED"})
        access = await AccessService.my_access(
            ctx.institution_id,
            ctx.user_id,
            fallback_persona=_LEGACY_PERSONA.get(ctx.role, ctx.role),
        )
        held = frozenset(Capability(c) for c in access["capabilities"])
        if capability not in held:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "CAPABILITY_REQUIRED",
                    "capability": capability.value,
                },
            )
        return ContextualAccess(
            tenant_id=ctx.institution_id,
            user_id=ctx.user_id,
            persona=access["persona"] or ctx.role,
            capabilities=held,
            hostel_id=access["hostel_id"],
            stock_location_id=access["stock_location_id"],
        )

    return dependency
