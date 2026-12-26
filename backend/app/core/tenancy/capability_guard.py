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
from app.core.tenancy.capabilities import (
    DEFAULT_TEMPLATE,
    Capability,
    resolve_capabilities,
    template_for_config,
)
from app.core.tenancy.entitlements import effective_modules


def _resolve_template(rows: list[tuple], modules: frozenset) -> str:
    """The tenant's configured persona template, defaulting to departmental.

    Only active, entitled modules may configure the template; a stale disabled
    module must not silently change a person's permissions.
    """
    bought = {str(module) for module in modules}
    for code, _enabled, _expires, config in rows:
        if code not in bought:
            continue
        candidate = template_for_config(config)
        if candidate != DEFAULT_TEMPLATE:
            return candidate
    return DEFAULT_TEMPLATE


async def resolve_user_capabilities(session, institution_id: str, user_id: str, role: str) -> frozenset:
    """Resolve one user's effective capabilities from module ceiling, persona
    overrides and per-user GRANT/DENY overlays. Reads live rows on every call,
    so revocation takes effect immediately. An explicit DENY always wins.
    """
    from app.models.idcard_user_access import IdcardUserCapability
    from app.models.institution_module import InstitutionModule
    from app.models.role_capability import RoleCapability

    rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
                InstitutionModule.config,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    modules = effective_modules(
        [(code, bool(enabled), expires) for code, enabled, expires, _config in rows],
        now=datetime.now(UTC),
    )
    overrides = {
        row.capability: bool(row.allowed)
        for row in (
            await session.execute(
                select(RoleCapability).where(
                    RoleCapability.institution_id == institution_id,
                    RoleCapability.persona == role,
                )
            )
        ).scalars().all()
    }
    overlays = {
        row.capability: row.effect
        for row in (
            await session.execute(
                select(IdcardUserCapability).where(
                    IdcardUserCapability.institution_id == institution_id,
                    IdcardUserCapability.user_id == user_id,
                )
            )
        ).scalars().all()
    }
    template = _resolve_template(rows, modules)
    effective = set(resolve_capabilities(
        template=template, persona=role, modules=modules, overrides=overrides
    ))
    for name, effect in overlays.items():
        try:
            cap = Capability(name)
        except ValueError:
            continue
        if effect == "DENY":
            effective.discard(cap)
        elif effect == "GRANT":
            effective.add(cap)
    return frozenset(effective)


async def ensure_capability(ctx: AuthContext, capability: Capability) -> None:
    """Reusable check for dependencies that need a dynamic capability."""
    if not ctx.institution_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "TENANT_MISMATCH"},
        )

    factory = get_session_factory()
    async with factory() as session:
        effective = await resolve_user_capabilities(
            session, ctx.institution_id, ctx.user_id, ctx.role
        )
    if capability not in effective:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "CAPABILITY_DENIED",
                "message": f"Missing capability {capability.value}",
            },
        )


def require_capability(capability: Capability) -> Callable:
    """Return a dependency that allows the request only with `capability`."""

    async def _guard(ctx: AuthContext = Depends(authorize())) -> AuthContext:
        await ensure_capability(ctx, capability)
        return ctx

    return _guard


__all__ = ["ensure_capability", "require_capability", "resolve_user_capabilities"]
