from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, Header, HTTPException, status

from app.core.rbac.permissions import Permission, UserMode
from app.core.rbac.policies import has_permission

if TYPE_CHECKING:
    from app.core.authorization import AuthContext


def require_permission(permission: Permission):
    """Dependency factory to enforce permissions using the unified AuthContext.

    Usage: @router.get("/", dependencies=[Depends(require_permission(Permission.TENANT_VIEW))])
    """
    from app.core.authorization import authorize

    def check_permission(
        ctx: AuthContext = Depends(authorize()),
    ):
        if not has_permission(ctx.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {permission}",
            )
        return ctx

    return check_permission


def require_infra_mode(
    x_mode: str = Header(default=UserMode.PLATFORM, alias="X-App-Mode"),
):
    """Enforces that the request is made in INFRASTRUCTURE mode.

    Used for physical provisioning routes.
    """
    from app.core.authorization import authorize

    def dependency(
        ctx: AuthContext = Depends(authorize()),
    ):
        if not has_permission(ctx.role, Permission.ROOM_PROVISION):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User not authorized for infrastructure operations",
            )

        if x_mode != UserMode.INFRASTRUCTURE:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Operation requires Infrastructure Mode (X-App-Mode: infra)",
            )

        return ctx

    return dependency
