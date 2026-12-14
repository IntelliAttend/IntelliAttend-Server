"""One fail-closed gate for off-service tenants.

``authorize()`` already blocks suspended/archived tenants on the Firebase-user
HTTP path, but several other doors do not go through it: scoped API tokens,
auth verification endpoints, WebSocket sockets (including ticket redemption),
bus-device tokens and cross-tenant background jobs. Every one of those asks
this module instead of hardcoding ``status="active"``.

Only the three off-service states are refused. Pre-live tenants
(``provisioning``/``configuring``/``validating``) may still sign in to finish
onboarding, exactly as before; pass ``allow_pre_live=False`` where an
operational (non-onboarding) action needs a truly live campus.

Platform identity is deliberately out of scope: the platform operator is not
a tenant and may act on any tenant by design.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.errors import TenantSuspendedError
from app.core.tenant_lifecycle import OFF_SERVICE_STATES
from app.models.institution import Institution


async def institution_status(
    tenant_id: str, *, session: AsyncSession | None = None
) -> str | None:
    """The institution's lifecycle status, or None when the row is missing."""
    if not tenant_id:
        return None
    if session is not None:
        return await session.scalar(
            select(Institution.status).where(Institution.id == tenant_id)
        )
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as owned:
        return await owned.scalar(
            select(Institution.status).where(Institution.id == tenant_id)
        )


async def assert_tenant_live(
    tenant_id: str,
    *,
    session: AsyncSession | None = None,
    allow_pre_live: bool = True,
) -> str:
    """Fail closed when a tenant is suspended, exiting, archived or unknown.

    Returns the status on success so callers can stamp an accurate
    ``TenantContext`` instead of assuming ``"active"``.
    """
    status = await institution_status(tenant_id, session=session)
    if status is None:
        raise TenantSuspendedError(
            f"Institution {tenant_id!r} not found — access denied."
        )
    if status in OFF_SERVICE_STATES:
        raise TenantSuspendedError(
            f"Institution {tenant_id!r} is {status} — access denied."
        )
    if not allow_pre_live and status != "active":
        raise TenantSuspendedError(
            f"Institution {tenant_id!r} is {status} — not live."
        )
    return status


async def live_tenant_ids(session: AsyncSession | None = None) -> frozenset[str]:
    """Tenant ids that operational background jobs may still touch.

    Pre-live tenants are included here (they can sign in and configure), but
    background *delivery* jobs that need a live campus should keep their
    stricter ``status == "active"`` filter.
    """
    if session is not None:
        rows = (await session.execute(select(Institution.id, Institution.status))).all()
        return frozenset(
            str(row[0]) for row in rows if row[1] not in OFF_SERVICE_STATES
        )
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as owned:
        rows = (await owned.execute(select(Institution.id, Institution.status))).all()
    return frozenset(str(row[0]) for row in rows if row[1] not in OFF_SERVICE_STATES)


__all__ = ["assert_tenant_live", "institution_status", "live_tenant_ids"]
