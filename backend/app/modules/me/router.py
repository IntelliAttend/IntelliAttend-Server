"""Login is the projection target — me/capabilities is what the UI renders.

One authenticated request answers: what did this tenant buy (modules) and what
may this person do (capabilities). Platform operators get modules + empty
capabilities (their surface is /platform, not the tenant console).
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.capabilities import (
    DEFAULT_TEMPLATE,
    resolve_capabilities,
    template_for_config,
)

router = APIRouter(tags=["Me"])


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

    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_module import InstitutionModule
    from app.models.role_capability import RoleCapability

    factory = get_session_factory()
    try:
        async with factory() as session:
            rows = (
                await session.execute(
                    select(
                        InstitutionModule.module_code,
                        InstitutionModule.enabled,
                        InstitutionModule.expires_at,
                        InstitutionModule.config,
                    ).where(InstitutionModule.institution_id == ctx.institution_id)
                )
            ).all()
            modules = effective_modules(
                [(c, bool(e), x) for c, e, x, _cfg in rows], now=datetime.now(UTC)
            )
            template = DEFAULT_TEMPLATE
            bought_modules = {str(m) for m in modules}
            for code, _enabled, _expires, config in rows:
                if code not in bought_modules:
                    continue
                candidate = template_for_config(config)
                if candidate != DEFAULT_TEMPLATE:
                    template = candidate
                    break
            persona = {"admin": "admin", "principal": "principal", "hod": "hod", "faculty": "faculty", "student": "student", "watchman": "watchman"}.get(ctx.role, ctx.role)
            overrides = {
                r.capability: bool(r.allowed)
                for r in (
                    await session.execute(
                        select(RoleCapability).where(RoleCapability.institution_id == ctx.institution_id, RoleCapability.persona == persona)
                    )
                ).scalars().all()
            }
            capabilities = resolve_capabilities(
                template=template, persona=persona, modules=modules, overrides=overrides
            )
    except Exception:
        # Pre-0052 schema (rollout window): template defaults, never 500.
        return {
            "tenant_id": ctx.institution_id,
            "persona": None,
            "modules": [],
            "capabilities": [],
            "template": DEFAULT_TEMPLATE,
            "schema": "pre-0052",
        }
    return {
        "tenant_id": ctx.institution_id,
        "persona": persona,
        "modules": sorted(str(m) for m in modules),
        "capabilities": sorted(str(c) for c in capabilities),
        "template": template,
    }
