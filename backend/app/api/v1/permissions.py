"""
Permissions API — returns the current user's role and permission set.

This endpoint is called by the frontend after login to populate the
auth store with the user's permissions for UI gating.
"""

import logging

from fastapi import APIRouter, Depends

from app.core.authorization import AuthContext, authorize
from app.core.rbac.policies import get_role_permissions

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/permissions")
async def get_permissions(ctx: AuthContext = Depends(authorize())):
    """Return the current user's role and permission list.

    The frontend uses this to:
    1. Store permissions in auth context
    2. Gate UI components via <Can permission="...">
    3. Filter sidebar navigation items
    """
    permissions = get_role_permissions(ctx.role)
    return {
        "role": ctx.role,
        "permissions": [p.value for p in permissions],
        "institution_id": ctx.institution_id,
        "department_id": ctx.department_id,
    }
