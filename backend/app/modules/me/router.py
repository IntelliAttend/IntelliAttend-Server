"""Login is the projection target — me/capabilities is what the UI renders.

One authenticated request answers: what did this tenant buy (modules) and what
may this person do (capabilities). An active contextual role assignment (see
``app.modules.access``) overrides the legacy ``users.role`` persona. Platform
operators get modules + empty capabilities (their surface is /platform).
"""

from fastapi import APIRouter, Depends, HTTPException

from app.core.authorization import AuthContext, authorize
from app.modules.access.service import AccessService

router = APIRouter(tags=["Me"])

_LEGACY_PERSONA = {
    "admin": "admin",
    "principal": "principal",
    "hod": "hod",
    "faculty": "faculty",
    "student": "student",
    "watchman": "watchman",
}


@router.get("/api/v1/me/capabilities")
async def my_capabilities(ctx: AuthContext = Depends(authorize())):
    """Effective modules + capabilities for the signed-in person."""
    if ctx.role == "super_admin" and not ctx.institution_id:
        return {
            "tenant_id": None,
            "persona": "super_admin",
            "modules": [],
            "capabilities": [],
            "template": "platform",
        }
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})

    try:
        access = await AccessService.my_access(
            ctx.institution_id,
            ctx.user_id,
            fallback_persona=_LEGACY_PERSONA.get(ctx.role, ctx.role),
        )
    except Exception:
        # Pre-0052/0054 schema (rollout window): template defaults, never 500.
        return {
            "tenant_id": ctx.institution_id,
            "persona": None,
            "modules": [],
            "capabilities": [],
            "template": "departmental",
            "schema": "pre-0052",
        }

    return {
        "tenant_id": access["tenant_id"],
        "persona": access["persona"],
        "modules": access["modules"],
        "capabilities": access["capabilities"],
        "template": "departmental",
        "hostel_id": access["hostel_id"],
        "stock_location_id": access["stock_location_id"],
    }
