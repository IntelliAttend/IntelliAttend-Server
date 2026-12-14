"""
Permissions API — returns the current user's role and permission set.

This endpoint is called by the frontend after login to populate the
auth store with the user's permissions for UI gating.

The permission list is the **authoritative, resolved** set — institution
roles, permission grants, module entitlement and the permission ceiling —
exactly what ``AuthContext.permissions`` holds after ``authorize()`` ran
``resolve_access``. It is NOT the legacy static role map, so a tenant-defined
role (e.g. ``exam_cell``) is honoured and a legacy role name (e.g. ``admin``)
never grants access the institution did not assign.
"""

import logging

from fastapi import APIRouter, Depends

from app.core.authorization import AuthContext, authorize

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/permissions")
async def get_permissions(ctx: AuthContext = Depends(authorize())):
    """Return the current user's role and resolved permission list.

    The frontend uses this to:
    1. Store permissions in auth context
    2. Gate UI components via <Can permission="...">
    3. Filter sidebar navigation items
    """
    return {
        "role": ctx.role,
        "persona": ctx.persona,
        "permissions": sorted(ctx.permissions),
        "institution_id": ctx.institution_id,
        "department_id": ctx.department_id,
    }
