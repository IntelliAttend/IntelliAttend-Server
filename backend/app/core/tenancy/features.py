"""Resolve a tenant's effective client surfaces and functions.

Three layers, most general to most specific:

    module effective?   -> is the capability area bought at all?
    client enabled?     -> does the app exist for this tenant?
    function override?  -> is this one function switched off?

Absence of an explicit row means "use the default". An explicit row wins.
The result is the single source of truth for both the API gate and the UI.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.core.tenancy.entitlements import Module, effective_modules
from app.core.tenancy.repository import scope_select


async def tenant_modules(session: Any, institution_id: str) -> frozenset[Module]:
    from datetime import UTC, datetime

    from app.models.institution_module import InstitutionModule

    rows = (
        await session.execute(
            scope_select(
                select(
                    InstitutionModule.module_code,
                    InstitutionModule.enabled,
                    InstitutionModule.expires_at,
                ),
                InstitutionModule,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    return effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))


async def effective_surfaces(
    session: Any,
    institution_id: str,
    *,
    client_specs: tuple[dict[str, Any], ...],
    surface_functions: dict[str, tuple[dict[str, str], ...]],
    modules: frozenset[Module] | None = None,
) -> list[dict[str, Any]]:
    """Every client with its functions and their effective enabled state."""
    from app.core.tenancy.entitlements import CATALOG, ModuleStatus, parse_module
    from app.models.institution_client import InstitutionClient
    from app.models.institution_function_override import InstitutionFunctionOverride

    modules = modules if modules is not None else await tenant_modules(session, institution_id)
    codes = {str(m) for m in modules}

    stored_clients = {
        r.client_code: r
        for r in (
            await session.execute(
                scope_select(select(InstitutionClient), InstitutionClient).where(
                    InstitutionClient.institution_id == institution_id
                )
            )
        ).scalars().all()
    }
    overrides = {
        (r.client_code, r.function_code): bool(r.enabled)
        for r in (
            await session.execute(
                scope_select(select(InstitutionFunctionOverride), InstitutionFunctionOverride).where(
                    InstitutionFunctionOverride.institution_id == institution_id
                )
            )
        ).scalars().all()
    }

    out: list[dict[str, Any]] = []
    for spec in client_specs:
        row = stored_clients.get(spec["code"])
        implies = spec.get("implies")
        client_enabled = bool(row.enabled) if row else (implies is None or implies in codes)
        functions = []
        for fn in surface_functions.get(spec["code"], ()):
            try:
                fn_spec = CATALOG[parse_module(fn["module"])]
            except Exception:
                continue
            if fn_spec.status is not ModuleStatus.SHIPPING:
                continue
            default = client_enabled and fn["module"] in codes
            key = (spec["code"], fn["code"])
            enabled = overrides[key] if key in overrides else default
            functions.append(
                {
                    "code": fn["code"],
                    "label": fn["label"],
                    "module": fn["module"],
                    "enabled": bool(enabled),
                }
            )
        out.append(
            {
                "code": spec["code"],
                "name": spec["name"],
                "enabled": client_enabled,
                "priority": int(row.priority) if row else int(spec["priority"]),
                "functions": functions,
            }
        )
    return sorted(out, key=lambda s: (s["priority"], s["code"]))


async def function_enabled(
    session: Any,
    institution_id: str,
    client_code: str,
    function_code: str,
) -> bool:
    """True only when module, client and function switches all allow it."""
    from app.modules.platform.service import CLIENT_SURFACES, SURFACE_FUNCTIONS

    specs = tuple(s for s in CLIENT_SURFACES if s["code"] == client_code)
    if not specs:
        return True  # unknown client: do not invent a deny
    try:
        surfaces = await effective_surfaces(
            session, institution_id, client_specs=specs, surface_functions=SURFACE_FUNCTIONS
        )
    except Exception as exc:
        msg = str(exc).lower()
        if "no such table" in msg or "does not exist" in msg:
            return True  # pre-0071 schema: no override exists, keep old behaviour
        raise
    if not surfaces or not surfaces[0]["enabled"]:
        return False
    return any(f["code"] == function_code and f["enabled"] for f in surfaces[0]["functions"])
