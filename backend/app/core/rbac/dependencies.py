from fastapi import Depends, Header, HTTPException, status

from app.core.rbac.permissions import Permission, UserMode
from app.core.rbac.policies import has_permission
from app.core.security import get_current_user
from app.schemas.auth_schema import UserProfile


def require_permission(permission: Permission):
    """
    Dependency factory to enforce permissions.
    Usage: @router.get("/", dependencies=[Depends(require_permission(Permission.TENANT_VIEW))])
    """

    def check_permission(user: UserProfile = Depends(get_current_user)):
        if not has_permission(user.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {permission}",
            )
        return user

    return check_permission


def require_infra_mode(
    x_mode: str = Header(default=UserMode.PLATFORM, alias="X-App-Mode"),
    user: UserProfile = Depends(get_current_user),
):
    """
    Enforces that the request is made in INFRASTRUCTURE mode.
    Used for physical provisioning routes.
    """
    # 1. Check if user has permission generally
    if not has_permission(user.role, Permission.ROOM_PROVISION):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User not authorized for infrastructure operations",
        )

    # 2. Check if explicit mode header is set
    if x_mode != UserMode.INFRASTRUCTURE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Operation requires Infrastructure Mode (X-App-Mode: infra)",
        )

    return user
