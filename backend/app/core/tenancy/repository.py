"""TenantRepository — the data-access choke point.

Reads are scoped, writes are stamped, never trusted (MULTITENANCY.md I2/I3):

  - scope_select(stmt, Model) injects `WHERE Model.institution_id == ctx.tenant_id`
  - stamp_instance(obj) sets institution_id from the context and rejects
    a mismatching value
  - belongs_to_current_tenant(obj) is the cross-tenant read guard: a row from
    another tenant is invisible (callers return 404, not 403 — D7)

Legacy tables without an institution_id column (42 tables pending the
Phase 1 schema completion) pass through unfiltered so this change does not
break MRCET production. They must not be copied into new code; new tables
carry institution_id from day one. When a helper is called without a
TenantContext and the caller is not @platform_level, it raises instead of
querying — missing context never falls back to a default institution.
"""

from __future__ import annotations

import logging
from typing import Any, TypeVar

from app.core.tenancy.context import get_tenant_context
from app.core.tenancy.errors import TenantContextMissingError, TenantMismatchError

logger = logging.getLogger(__name__)

T = TypeVar("T")


def _model_tenant_column(model: Any) -> Any | None:
    """Return the model's institution_id attribute, or None if absent."""
    return getattr(model, "institution_id", None)


def scope_select(stmt: Any, model: Any, *, allow_no_campus: bool = False) -> Any:
    """Return `stmt` filtered to the current tenant.

    Raises TenantContextMissingError when no context is set (fail closed).
    Models without an institution_id column pass through unchanged — that
    is a Phase 1 schema gap, not a hidden default.

    ``allow_no_campus=True`` is for the paths that run *before* a campus is
    known — device authentication, where the board proves itself by a
    globally unique id and the campus is read *from* the row being fetched.
    Those paths filter by campus whenever a campus IS on the stack, and
    pass through only when there is none, so they never widen a filter
    that could be applied.
    """
    tenant_col = _model_tenant_column(model)
    if tenant_col is None:
        return stmt
    ctx = get_tenant_context()
    if ctx is None:
        if allow_no_campus:
            return stmt
        raise TenantContextMissingError(
            f"No tenant context — refusing to query {getattr(model, '__tablename__', model)!r}."
        )
    return stmt.where(tenant_col == ctx.tenant_id)


def stamp_instance(obj: Any, *, platform: bool = False) -> None:
    """Stamp institution_id on a pending write from the current context.

    A client-supplied institution_id that disagrees with the context is a
    TENANT_MISMATCH, never silently accepted. Objects without the column
    are untouched (legacy tables — see module docstring).
    """
    if not hasattr(obj, "institution_id"):
        return
    ctx = get_tenant_context()
    if ctx is None:
        if platform:
            return
        raise TenantContextMissingError(
            "No tenant context — refusing to write tenant-owned rows."
        )
    current = getattr(obj, "institution_id", None)
    if current is None:
        obj.institution_id = ctx.tenant_id  # type: ignore[attr-defined]
    elif str(current) != str(ctx.tenant_id):
        raise TenantMismatchError(
            f"Row belongs to {current!r} but request tenant is {ctx.tenant_id!r}."
        )


def belongs_to_current_tenant(obj: Any, *, platform: bool = False) -> bool:
    """Cross-tenant read guard. False means 'treat as not found' (404)."""
    if not hasattr(obj, "institution_id"):
        return True
    ctx = get_tenant_context()
    if ctx is None:
        if platform:
            return True
        raise TenantContextMissingError(
            "No tenant context — refusing to read tenant-owned rows."
        )
    return str(obj.institution_id) == str(ctx.tenant_id)


def stamp_if_context(obj: Any) -> None:
    """Stamp when a TenantContext exists; otherwise leave the row unset.

    Transitional helper while creation sites move to full stamping (the
    0048 NOT NULL migration). Request-scoped writers get the tenant;
    device-auth and background writers leave NULL for the validator to
    flag instead of 500ing. A mismatching value still raises.
    """
    from app.core.tenancy.context import get_tenant_context

    if get_tenant_context() is None:
        return
    stamp_instance(obj)


def guard_fetch_or_none(obj: Any | None) -> Any | None:
    """Fetch-by-id helper: return obj only if it is visible and tenant-safe.

    Usage: `row = guard_fetch_or_none(await session.get(Model, id))`
    A row from another tenant becomes None so the route returns 404.

    Two cases deliberately pass through:

    * **no tenant on the stack** - the caller is *deriving* the tenant from
      this row (device authentication: the board's own user row says which
      campus it belongs to). There is nothing to compare against yet, and
      raising here would break every board heartbeat.
    * **a platform-level context** - the platform console reads across
      tenants on purpose, and every such read is audited in
      ``platform_audit_events``.

    The fail-closed guarantee for *queries* is unaffected: ``scope_select``
    still raises when no tenant is on the stack.
    """
    if obj is None:
        return None

    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    if ctx is None:
        return obj
    if ctx.status == "platform" or ctx.role == "super_admin":
        return obj
    return obj if belongs_to_current_tenant(obj) else None


__all__ = [
    "belongs_to_current_tenant",
    "guard_fetch_or_none",
    "scope_select",
    "stamp_if_context",
    "stamp_instance",
]
