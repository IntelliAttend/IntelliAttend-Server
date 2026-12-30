"""Tenant request context — the choke point for multi-institution thinking.

Every authenticated request that touches tenant data MUST carry a
TenantContext. If none is set, the request fails closed: no query is
issued, no default institution is used, no heuristic is consulted.

Set by `authorize()` / `get_authenticated_user` after the Firebase token
and the user row agree on the tenant. Read by `TenantRepository`
(app.core.tenancy.repository) and by the `require_module` gate.

The three concerns stay separate (MULTITENANCY.md):
  - isolation   -> this context's tenant_id
  - entitlement -> context.modules (from InstitutionModule rows)
  - variation   -> typed settings resolved later, not here
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable, TypeVar

from fastapi import Depends, HTTPException, Request

from app.core.tenancy.entitlements import (
    Module,
    assert_module,
    assert_module_access,
    effective_access_modes,
    effective_modules,
)
from app.core.tenancy.errors import (
    TenantContextMissingError,
    TenantMismatchError,
    TenantSuspendedError,
)
from app.core.tenant_lifecycle import PRE_LIVE_STATES

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True)
class TenantContext:
    """Immutable per-request tenant identity + entitlement snapshot."""

    tenant_id: str
    organization_id: str | None = None
    org_role: str | None = None
    slug: str = ""
    timezone: str = "Asia/Kolkata"
    isolation_mode: str = "pool"
    status: str = "active"
    user_id: str = ""
    role: str = ""
    modules: frozenset[Module] = field(default_factory=frozenset)
    module_access: dict[str, str] = field(default_factory=dict)
    entitlement_version: int = 1
    #: Active branch/campus selected via X-Campus-ID. None = whole institution
    #: (or an unrestricted user who has not picked a branch).
    campus_id: str | None = None
    #: Campuses this user may ever access. None = unrestricted (institution-wide
    #: roles); a frozenset (possibly empty = no branch access) is the strict
    #: allow-list for branch-scoped roles from user_campuses.
    accessible_campus_ids: frozenset[str] | None = None


_current_tenant: ContextVar[TenantContext | None] = ContextVar(
    "current_tenant_context", default=None
)


def set_tenant_context(ctx: TenantContext | None) -> None:
    _current_tenant.set(ctx)


def clear_tenant_context() -> None:
    _current_tenant.set(None)


@contextmanager
def system_context(name: str = "system"):
    """Run a cross-tenant background job with the RLS platform exemption.

    Use plain (not scope_select) queries inside: there is no single tenant to
    filter on, and the database policy is what limits the job's reach.
    """
    previous = get_tenant_context()
    set_platform_context(user_id=name)
    try:
        yield
    finally:
        set_tenant_context(previous)


def set_platform_context(*, user_id: str = "") -> None:
    """Mark this request as a platform operator, not a tenant request.

    The database session hook reads this to set ``app.current_platform``.
    Without it, RLS hides every tenant row from the platform console in
    production. ``tenant_id`` stays empty: a platform request is not a
    request on behalf of any one tenant.
    """
    set_tenant_context(
        TenantContext(tenant_id="", status="platform", role="super_admin", user_id=user_id)
    )


def get_tenant_context() -> TenantContext | None:
    """Return the current tenant context, or None for public/platform paths."""
    return _current_tenant.get()


@contextmanager
def tenant_scope(tenant_id: str, *, role: str = "admin", status: str = "active"):
    """Run a block with a campus on the stack.

    Scripts and background workers write tenant data, and every tenant
    write now has to say which campus it is for. This is how they say it.

    The previous context is restored on the way out, so a seeder can run
    inside a process that already had one.
    """
    previous = get_tenant_context()
    set_tenant_context(
        TenantContext(tenant_id=tenant_id, role=role, status=status, slug="")
    )
    try:
        yield
    finally:
        set_tenant_context(previous)


def get_required_tenant() -> TenantContext:
    """Fail-closed accessor. Raises if no tenant context is on the stack.

    This is the choke point: a route or service that needs tenant data must
    call this (directly or via scope_select / require_module) and die loudly
    if authentication never established one.
    """
    ctx = _current_tenant.get()
    if ctx is None:
        raise TenantContextMissingError(
            "No tenant context on this request — authentication did not "
            "establish an institution. Refusing to issue tenant queries."
        )
    return ctx


def platform_level(func: F) -> F:
    """Mark a handler/service as intentionally cross-tenant.

    Platform paths (health, tenant resolve, super_admin operations) do not
    carry a TenantContext. This decorator is the explicit opt-out so that
    'no tenant' is a declared state, never an accident. Audited callers
    should log actor + route + timestamp.
    """
    func.__platform_level__ = True  # type: ignore[attr-defined]
    return func


def is_platform_level(func: Any) -> bool:
    return bool(getattr(func, "__platform_level__", False))


async def _load_module_rows(session: Any, institution_id: str) -> list[tuple]:
    """The tenant's module entitlement rows, tolerant of the schema version.

    Prefers ``(code, enabled, expires_at, access_mode)``. A database that
    predates 0114 has no ``access_mode`` column, so fall back to the
    three-column shape. Never raises: an unreadable entitlement table yields
    no modules (fail closed) rather than failing the whole request.
    """
    from sqlalchemy import select

    from app.models.institution_module import InstitutionModule

    try:
        mod_result = await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
                InstitutionModule.access_mode,
            ).where(InstitutionModule.institution_id == institution_id)
        )
        return [
            (code, bool(en), exp, mode) for code, en, exp, mode in mod_result.all()
        ]
    except Exception as exc:  # pre-0114 schema (dev before access_mode)
        logger.debug("Institution modules access_mode unavailable: %s", exc)
        try:
            await session.rollback()
        except Exception:
            pass
        try:
            mod_result = await session.execute(
                select(
                    InstitutionModule.module_code,
                    InstitutionModule.enabled,
                    InstitutionModule.expires_at,
                ).where(InstitutionModule.institution_id == institution_id)
            )
            return [(code, bool(en), exp) for code, en, exp in mod_result.all()]
        except Exception as exc2:
            logger.warning("Institution modules lookup failed: %s", exc2)
            return []


async def _load_effective_modules(
    session: Any, institution_id: str
) -> tuple[frozenset[Module], dict[str, str]]:
    """Effective modules and their access modes for a tenant."""
    rows = await _load_module_rows(session, institution_id)
    now = datetime.now(UTC)
    return effective_modules(rows, now=now), effective_access_modes(rows, now=now)


async def resolve_tenant_context(
    user: Any,
    decoded_claims: dict[str, Any] | None = None,
    *,
    organization_id: str | None = None,
    org_role: str | None = None,
    claim_scope_override: bool = False,
) -> TenantContext:
    """Build the TenantContext for an authenticated user row.

    Shared by `authorize()` and `get_authenticated_user` so the two auth
    paths cannot drift. Enforces D6/D7:
      - user.institution_id must be present and reference an active institution
      - Firebase custom claim `tenant_id`, when present, must match the row
        (a mismatch is TENANT_MISMATCH, never 'use the DB value')

    Claim-absent behaviour: existing Firebase users have no custom claims
    yet (issuance lands with a later phase). Absence logs a warning and
    does not deny — the user-row check above still binds every query.
    Presence + mismatch denies immediately.

    Requires a database session via get_session_factory. Callers that run
    against a legacy database without institutions rows get 403, not a
    fallback institution.
    """
    decoded_claims = decoded_claims or {}
    institution_id = getattr(user, "institution_id", None)
    role = getattr(user, "role", "") or ""

    # I5: super_admin is the only cross-tenant role. A platform admin with
    # no home institution runs context-free (platform level, audited by the
    # caller). Every other role must resolve to an active tenant.
    if role == "super_admin" and not institution_id:
        return TenantContext(
            tenant_id="",
            user_id=getattr(user, "id", "") or "",
            role=role,
            status="platform",
        )
    if not institution_id:
        raise TenantMismatchError(
            "Authenticated user has no institution_id — refusing access."
        )

    claim_org = decoded_claims.get("org_id")
    if claim_org is not None and organization_id and str(claim_org) != str(organization_id):
        raise TenantMismatchError(
            "Token organization does not match the active institution's organization."
        )

    claim_tenant = decoded_claims.get("tenant_id")
    # Multi-unit / org-member sessions are bound by DB membership + the selected
    # institution; a legacy scalar tenant_id claim must not lock them to one unit.
    if claim_scope_override:
        claim_tenant = None
    if claim_tenant is not None and str(claim_tenant) != str(institution_id):
        logger.warning(
            "TENANT_MISMATCH claim=%s user=%s row=%s",
            claim_tenant,
            getattr(user, "id", None),
            institution_id,
        )
        raise TenantMismatchError(
            "Token tenant does not match the user record — refusing access."
        )
    if claim_tenant is None:
        logger.debug(
            "No tenant_id custom claim for user=%s (claims issuance pending); "
            "binding to user-row institution_id=%s",
            getattr(user, "id", None),
            institution_id,
        )

    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await session.execute(
                select(Institution).where(Institution.id == institution_id)
            )
            institution = result.scalar_one_or_none()
        except Exception as exc:
            # Legacy/test databases may not have institutions tables (sqlite
            # suite, dev before 0043). Bind to the user-row tenant instead of
            # 500ing — still scoped to that tenant, never a default tenant.
            # Production (table present, row missing) hits the mismatch below.
            msg = str(exc).lower()
            if "no such table" in msg or "does not exist" in msg:
                logger.warning(
                    "Institutions registry unavailable — binding to user-row "
                    "institution_id=%s (legacy/test database)",
                    institution_id,
                )
                # The institutions row is unreadable (missing table, or a
                # column the ORM now selects — e.g. institutions.entitlement_version,
                # added in 0114, on a database that predates it). Roll back the
                # aborted transaction, then resolve entitlements from the
                # module table alone so permissions and module gates keep
                # working instead of degrading to "no modules, no permissions".
                try:
                    await session.rollback()
                except Exception:
                    pass
                modules, access_modes = await _load_effective_modules(
                    session, institution_id
                )
                return TenantContext(
                    tenant_id=str(institution_id),
                    organization_id=organization_id,
                    org_role=org_role,
                    user_id=getattr(user, "id", "") or "",
                    role=role,
                    modules=modules,
                    module_access=access_modes,
                )
            raise
        if institution is None:
            raise TenantMismatchError(
                f"Institution {institution_id!r} not found — refusing access."
            )
        inst_status = getattr(institution, "status", "active")
        # DB rows always return a string; tolerate test doubles whose status
        # is not a string (unmocked attribute) as active.
        #
        # Two families of non-live state, and they are treated differently.
        #
        # **Pre-live** (`provisioning`, `configuring`, `validating`): the
        # school is still building itself. It MUST be able to sign in and
        # configure - departments, terms, timetable, staff - because that
        # is the entire point of the pre-live states. What it may not do is
        # be *live*: the readiness gate has not passed, the platform has
        # not declared it ready, and the things that key off a live tenant
        # (the period-alert sender) key off `active`, not off "signed in".
        #
        # **Off** (`suspended`, `exiting`, `archived`): the school is not
        # using the product. Nobody may sign in. This is the behaviour that
        # existed before the lifecycle, and it is preserved exactly.
        if isinstance(inst_status, str) and inst_status != "active":
            if inst_status in PRE_LIVE_STATES:
                logger.info(
                    "TENANT_PRE_LIVE tenant=%s status=%s — the tenant may sign in "
                    "to configure itself, but it is not live",
                    institution_id,
                    inst_status,
                )
            else:
                raise TenantSuspendedError(
                    f"Institution {institution_id!r} is {inst_status} — access denied."
                )

        rows = await _load_module_rows(session, institution_id)

    now = datetime.now(UTC)
    modules = effective_modules(rows, now=now)
    access_modes = effective_access_modes(rows, now=now)
    return TenantContext(
        tenant_id=str(institution_id),
        organization_id=organization_id or getattr(institution, "organization_id", None),
        org_role=org_role,
        slug=getattr(institution, "slug", "") or "",
        timezone=getattr(institution, "timezone", "Asia/Kolkata") or "Asia/Kolkata",
        isolation_mode=getattr(institution, "isolation_mode", "pool") or "pool",
        status=getattr(institution, "status", "active") or "active",
        user_id=getattr(user, "id", "") or "",
        role=getattr(user, "role", "") or "",
        modules=modules,
        module_access=access_modes,
        entitlement_version=int(getattr(institution, "entitlement_version", 1) or 1),
    )


def require_module(module: Module):
    """FastAPI dependency factory: fail closed unless the tenant bought `module`.

    Usage: `Depends(require_module(Module.SMARTBOARD))`.
    Returns a parameter-less callable so FastAPI mounts it at registration.
    NOTE: router-level dependencies run BEFORE endpoint auth, so a bare gate
    sees no TenantContext. Use `gated_route()` (chains off authorize()) for
    router registration.
    """

    async def _gate() -> TenantContext:
        ctx = get_required_tenant()
        assert_module(ctx.modules, module)
        return ctx

    return _gate


def require_module_read(module: Module):
    """Read gate: `active` and `grace_read_only` pass; `disabled` fails."""
    from app.core.authorization import AuthContext, authorize

    async def _gate(ctx: AuthContext = Depends(authorize())) -> TenantContext:
        tctx = get_required_tenant()
        assert_module_access(tctx.module_access, module, write=False)
        return tctx

    return _gate


def require_module_write(module: Module):
    """Write gate: only `active` passes; grace and disabled fail closed."""
    from app.core.authorization import AuthContext, authorize

    async def _gate(ctx: AuthContext = Depends(authorize())) -> TenantContext:
        tctx = get_required_tenant()
        assert_module_access(tctx.module_access, module, write=True)
        return tctx

    return _gate


def gated_route(module: Module):
    """Router-registration gate that runs AFTER authentication.

    Chains off a shared `authorize()` dependency (FastAPI caches sub-dependency
    results per request, so authorize() runs once): authorize sets the
    TenantContext, then this gate asserts the module. This is the I6 pattern
    for `include_router(..., dependencies=[Depends(gated_route(...))])`.
    """
    from app.core.authorization import AuthContext, authorize

    async def _route(ctx: AuthContext = Depends(authorize())) -> TenantContext:
        tctx = get_required_tenant()
        assert_module(tctx.modules, module)
        return tctx

    return _route


def gated_any_route(*modules: Module):
    """Router-registration gate that passes when ANY listed module is enabled.

    For route families shared by attendance and the independent admissions/fees
    desk (workflow, documents, exits, progression), so a tenant that buys the
    desk without attendance_core is not locked out of its own screens.
    """
    from app.core.authorization import AuthContext, authorize

    async def _route(ctx: AuthContext = Depends(authorize())) -> TenantContext:
        tctx = get_required_tenant()
        if not any(module in tctx.modules for module in modules):
            assert_module(tctx.modules, modules[0])
        return tctx

    return _route


def gated_client(client_code: str):
    """Fail closed when the tenant has switched this app surface off."""

    from app.core.authorization import AuthContext, authorize

    async def _client(ctx: AuthContext = Depends(authorize())) -> TenantContext:
        tctx = get_required_tenant()
        from app.core.database import get_session_factory
        from app.core.tenancy.features import effective_surfaces
        from app.modules.platform.service import CLIENT_SURFACES, SURFACE_FUNCTIONS

        factory = get_session_factory()
        try:
            async with factory() as session:
                surfaces = await effective_surfaces(
                    session,
                    tctx.tenant_id,
                    client_specs=tuple(s for s in CLIENT_SURFACES if s["code"] == client_code),
                    surface_functions=SURFACE_FUNCTIONS,
                    modules=tctx.modules,
                )
        except Exception as exc:
            # Pre-0071 schema (or a mocked test session): the switch tables do
            # not exist yet. Keep the old behaviour rather than locking everyone
            # out during rollout. Production has the tables.
            msg = str(exc).lower()
            if "no such table" not in msg and "does not exist" not in msg:
                raise
            return tctx
        if not surfaces or not surfaces[0]["enabled"]:
            raise HTTPException(status_code=403, detail={"error_code": "SURFACE_DISABLED"})
        return tctx

    return _client


def gated_function(client_code: str, function_code: str, path_prefix: str):
    """Function-level kill switch, applied only to matching request paths."""

    from app.core.authorization import AuthContext, authorize

    async def _function(request: Request, ctx: AuthContext = Depends(authorize())) -> TenantContext:
        tctx = get_required_tenant()
        if not request.url.path.startswith(path_prefix):
            return tctx
        from app.core.database import get_session_factory
        from app.core.tenancy.features import function_enabled

        factory = get_session_factory()
        async with factory() as session:
            allowed = await function_enabled(session, tctx.tenant_id, client_code, function_code)
        if not allowed:
            raise HTTPException(status_code=403, detail={"error_code": "FEATURE_DISABLED"})
        return tctx

    return _function


def gated_capability(capability: str, write_capability: str | None = None):
    """Deny a route family when the operator explicitly switched a capability OFF.

    Only explicit FALSE overrides deny. An untouched capability never changes
    behaviour, so mounting this gate cannot narrow access by accident.
    ``write_capability`` selects a second code for mutating HTTP methods.
    """
    from app.core.authorization import AuthContext, authorize

    async def _capability(
        request: Request, ctx: AuthContext = Depends(authorize())
    ) -> AuthContext:
        tctx = get_required_tenant()
        code = capability
        if write_capability and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            code = write_capability

        if tctx is None or not tctx.tenant_id:
            return ctx

        from app.core.database import get_session_factory
        from app.core.tenancy.access import effective_capability_denies

        factory = get_session_factory()
        try:
            async with factory() as session:
                denies = await effective_capability_denies(
                    session,
                    tctx.tenant_id,
                    ctx.user_id,
                    # The resolved institution role (e.g. "exam_cell") is the
                    # persona; fall back to the legacy role when the tenant has
                    # not defined its own roles.
                    ctx.persona or ctx.role or tctx.role,
                )
        except Exception:
            return ctx  # pre-0082 schema: no switch exists, keep behaviour
        if code in denies:
            raise HTTPException(
                status_code=403,
                detail={"error_code": "CAPABILITY_DISABLED", "message": "This capability is disabled for your role."},
            )
        return ctx

    return _capability


def gated_scoped_capability(capability: str):
    """Deny unless the actor holds `capability` at the requested tree node.

    Steps 1-3 of the central gate (identity, institution context, entitlement)
    are already performed by authorize() and the module/subscription gates
    mounted on the router. This dependency performs step 4: resolve bindings
    at the target node and its ancestors, merge them, and deny by default.

    The target node comes from the `X-Org-Unit` header. Without the header the
    gate is a no-op, so existing callers are unaffected.
    """
    from app.core.authorization import AuthContext, authorize

    async def _scoped(request: Request, ctx: AuthContext = Depends(authorize())) -> AuthContext:
        unit_id = request.headers.get("x-org-unit")
        if not unit_id:
            return ctx
        tctx = get_required_tenant()
        from app.core.database import get_session_factory
        from app.core.tenancy.scoped import scoped_can

        factory = get_session_factory()
        async with factory() as session:
            allowed = await scoped_can(
                session,
                institution_id=tctx.tenant_id,
                user_id=ctx.user_id,
                unit_id=unit_id,
                capability=capability,
                role=ctx.role,
            )
        if not allowed:
            raise HTTPException(
                status_code=403,
                detail={
                    "error_code": "SCOPED_CAPABILITY_DENIED",
                    "capability": capability,
                    "scope_node_id": unit_id,
                },
            )
        return ctx

    return _scoped


def gated_feature_flag(flag: str):
    """Deny when the tenant's editable plan does not include `flag`.

    This is the commercial gate (pipeline step 3), kept separate from role
    permissions. Editing the plan definition takes effect immediately.
    """
    from app.core.authorization import AuthContext, authorize

    async def _flag(ctx: AuthContext = Depends(authorize())) -> AuthContext:
        tctx = get_required_tenant()
        if tctx is None or not tctx.tenant_id:
            return ctx
        from app.core.database import get_session_factory
        from app.core.tenancy.plan_catalog import effective_plan
        from app.core.tenancy.quotas import _plan_for

        factory = get_session_factory()
        async with factory() as session:
            definition = await effective_plan(session, await _plan_for(session, tctx.tenant_id))
        if not definition["feature_flags"].get(flag, False):
            raise HTTPException(
                status_code=403,
                detail={
                    "error_code": "FEATURE_NOT_IN_PLAN",
                    "flag": flag,
                    "plan": definition["code"],
                },
            )
        return ctx

    return _flag


__all__ = [
    "TenantContext",
    "clear_tenant_context",
    "get_required_tenant",
    "gated_capability",
    "gated_client",
    "gated_function",
    "gated_feature_flag",
    "gated_route",
    "gated_scoped_capability",
    "get_tenant_context",
    "is_platform_level",
    "platform_level",
    "require_module",
    "resolve_tenant_context",
    "set_tenant_context",
]
