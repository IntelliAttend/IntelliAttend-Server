"""Apply the tenant variable on every transaction.

Why this exists
---------------
Row-level security reads a PostgreSQL session variable to decide which rows
a statement may see. Setting it was the job of the ``get_session()``
dependency - but **696** other places build their own session through
``get_session_factory()`` and never set it. So the variable was set on one
path out of many, and any code that took another path would silently read
every tenant's rows once the backstop is armed.

So the variable is now set by the session itself, on every transaction,
wherever the session came from. A service cannot forget it, because it never
has to remember it.

``SET LOCAL`` is transaction-scoped, so the value cannot leak to the next
transaction on a pooled connection. And when no tenant is on the stack the
variable is left unset, which makes ``current_setting(..., true)`` return
NULL - and ``NULL = anything`` is not true, so **an unset tenant sees
nothing**. That is the fail-closed direction we want.

Why the role variable is NOT set here
-------------------------------------
``app.current_user_role`` is deliberately left alone. The policy in
migration ``0066`` filters on the campus, not on the role, so it never
reads it.

But the *previous* policy (``0037``) reads it like this::

    USING (current_setting('app.current_user_role', true) != '')

That is a **permissive** policy, and PostgreSQL OR's permissive policies
together. So while that policy exists, a non-empty role variable makes it
match **every row of every campus**. Setting the role from here would arm
that trap in the window between deploying this code and applying migration
``0066``.

Leaving the role unset keeps the old gate closed: a non-owner connection
sees nothing rather than everything. ``0066`` drops the old policy, and
after that the role variable is free to be set again for the role-scoped
policies in ``app/core/rls.py``.
"""

from __future__ import annotations

import logging

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

TENANT_VAR = "app.current_institution_id"
# Deliberately NOT set by this hook - see the module docstring. Kept as a
# named constant so the reason it is absent is visible from one place.
ROLE_VAR = "app.current_user_role"
PLATFORM_VAR = "app.current_platform"


def _current_tenant() -> str | None:
    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    if ctx is None:
        return None
    return ctx.tenant_id or None


def _is_platform() -> bool:
    """A platform operator runs context-free, across every tenant.

    The policy allows that explicitly, through a separate session variable,
    so the exemption is visible at the database rather than hidden in the
    application.
    """
    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    if ctx is None:
        return False
    # Only an explicit platform context grants cross-tenant RLS exemption.
    # A super_admin who also owns a home institution must stay inside that
    # tenant unless a platform session was opened deliberately.
    return ctx.status == "platform"


def set_tenant_on_begin(session, transaction, connection) -> None:
    """Set the tenant variables at the start of every transaction.

    Registered as an ``after_begin`` hook, so it runs once per transaction
    on whatever connection the transaction happens to use - including a
    connection just returned to the pool.
    """
    if connection is None:
        return
    dialect = getattr(connection, "dialect", None)
    if dialect is None or dialect.name != "postgresql":
        # SQLite (tests) has no session variables.
        return

    tenant_id = _current_tenant()
    platform = _is_platform()
    if tenant_id is None and not platform:
        # No tenant on the stack. Leave the variables unset, so a policy
        # that compares against them hides every row rather than showing
        # every row.
        return

    try:
        # `set_config(..., is_local => true)` and not `SET LOCAL`.
        #
        # PostgreSQL's SET is a utility statement: it does not accept bind
        # parameters, so `SET LOCAL x = :param` is a syntax error. The error
        # aborts the transaction, and every query after it fails with
        # "current transaction is aborted" - which is exactly what happens
        # if the failure is swallowed here. `set_config` takes parameters
        # and is transaction-scoped in the same way.
        if platform:
            # The platform console reads across tenants. It says so
            # explicitly, and every such read is audited in
            # platform_audit_events.
            connection.execute(text(f"SELECT set_config('{PLATFORM_VAR}', 'true', true)"))
        if tenant_id is not None:
            connection.execute(
                text(f"SELECT set_config('{TENANT_VAR}', :inst, true)"),
                {"inst": tenant_id},
            )
    except Exception as exc:  # pragma: no cover - defensive
        # A failed statement leaves the transaction aborted, so this is not
        # a warning - it is the end of the transaction. Say so loudly.
        logger.error(
            "could not set the tenant variables (%s); this transaction is aborted",
            exc,
        )
        raise


async def bind_tenant_for_seed(session, institution_id: str) -> None:
    """Bind the tenant GUC for a provisioning insert in an already-open transaction.

    Used when creating a brand-new tenant (G-19): tables with FORCE RLS and no
    platform bypass, such as financial_years, must be seeded with the new
    institution's own GUC. Always paired with ``unbind_tenant_for_seed`` after
    the seed flush.
    """
    with session.no_autoflush:
        await session.execute(
            text(f"SELECT set_config('{TENANT_VAR}', :inst, true)"), {"inst": institution_id}
        )


async def unbind_tenant_for_seed(session) -> None:
    """Clear the provisioning GUC so later statements in the session fail closed."""
    with session.no_autoflush:
        await session.execute(text(f"SELECT set_config('{TENANT_VAR}', '', true)"))


def enforce_platform_audit(session) -> None:
    """Block a platform-context commit without an audit row in the transaction.

    Read-only platform queries are unaffected. Any pending insert/update/delete
    requires a PlatformAuditEvent written by `record_audit()` in the same
    transaction; a marker in `session.info` covers rows already flushed by
    SQLAlchemy autoflush.
    """
    from app.core.tenancy.context import get_tenant_context
    from app.models.platform_audit import PlatformAuditEvent

    ctx = get_tenant_context()
    if ctx is None or getattr(ctx, "status", "") != "platform":
        return
    mutated = bool(session.new or session.deleted or session.dirty)
    if not mutated:
        return
    pending_audit = any(isinstance(obj, PlatformAuditEvent) for obj in session.new)
    marked = bool(session.info.get("platform_audit_event_ids"))
    if not pending_audit and not marked:
        raise RuntimeError("PLATFORM_AUDIT_REQUIRED")


def filter_by_campus(execute_state) -> None:
    """Scope reads of campus-aware tables to the active branch / assignments.

    Applied at the session level so every ORM query in a request honours the
    branch context without each service having to remember it. No campus scope
    on the context = institution-wide reads, unchanged.
    """
    if not execute_state.is_select or not hasattr(execute_state.statement, "options"):
        return
    if execute_state.is_column_load or execute_state.is_relationship_load:
        return
    from hashlib import md5

    from sqlalchemy import bindparam
    from sqlalchemy.orm import with_loader_criteria

    from app.core.tenancy.campus_scope import (
        campus_criteria_expr,
        campus_filter_ids,
        campus_scoped_models,
    )

    ids = campus_filter_ids()
    if ids is None:
        return
    sorted_ids = tuple(sorted(ids))
    bind = None
    if sorted_ids:
        # A named expanding bindparam is a cacheable SQL expression; the name
        # is derived from the id set so different campus lists never share a
        # cached statement.
        key = "campus_ids_" + md5("|".join(sorted_ids).encode()).hexdigest()[:12]
        bind = bindparam(key, value=sorted_ids, expanding=True)
    execute_state.statement = execute_state.statement.options(
        *[
            with_loader_criteria(model, campus_criteria_expr(model, kind, bind))
            for model, kind in campus_scoped_models()
        ]
    )


def stamp_campus_on_write(session, flush_context, instances) -> None:
    """Stamp the active branch on new campus-aware rows that left it unset."""
    from app.core.tenancy.campus_scope import (
        active_campus_for_write,
        campus_scoped_models,
    )

    campus_id = active_campus_for_write()
    if not campus_id:
        return
    direct_models = tuple(
        m for m, kind in campus_scoped_models() if kind in {"direct", "fee_receipt"}
    )
    for obj in session.new:
        if isinstance(obj, direct_models) and getattr(obj, "campus_id", None) is None:
            obj.campus_id = campus_id


def install_tenant_session_hooks() -> None:
    """Attach the hook to the async session class.

    Called once, at import of this module's consumer (the app factory).
    """
    sync_class = AsyncSession.sync_session_class
    if getattr(sync_class, "_ia_tenant_hook_installed", False):
        return
    event.listen(sync_class, "after_begin", set_tenant_on_begin)
    event.listen(sync_class, "before_commit", enforce_platform_audit)
    event.listen(sync_class, "do_orm_execute", filter_by_campus)
    event.listen(sync_class, "before_flush", stamp_campus_on_write)
    sync_class._ia_tenant_hook_installed = True  # type: ignore[attr-defined]
    logger.info("tenant session hook installed")


install_tenant_session_hooks()

__all__ = [
    "ROLE_VAR",
    "TENANT_VAR",
    "install_tenant_session_hooks",
    "set_tenant_on_begin",
]
