"""Identity helpers - one correct way to derive a tenant-scoped identity.

The platform used to bake one school's domain into the code
(``f"{roll}@mrcet.ac.in"``), which meant every student created through that
path landed in the same tenant no matter who called it. There were two
copies of the mistake - one in the students module, one in the admissions
module - which is how it survived.

So there is one place now, and both call it.

Rules
-----
* A user's id is derived from the **tenant**, never from a literal domain.
* The email domain comes from the tenant's own setting, then its own
  ``institutions.domain``, then a slug-derived fallback.
* A missing tenant context is an error, not a default.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


class IdentityError(Exception):
    """Base class for identity failures."""


class NoTenantContextError(IdentityError):
    """No tenant is on the stack, so no identity can be derived."""


def require_tenant_id() -> str:
    """The current tenant id. Fails closed - there is no default tenant."""
    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    if ctx is None or not ctx.tenant_id:
        raise NoTenantContextError(
            "No tenant context - refusing to derive an identity for a row that "
            "would belong to an unknown school."
        )
    return ctx.tenant_id


async def tenant_email_domain(session: AsyncSession, institution_id: str) -> str:
    """The email domain for a tenant.

    Resolution order:
      1. the tenant's ``student_email_domain`` setting;
      2. the tenant's own ``institutions.domain``;
      3. a slug-derived fallback (``<slug>.school``).
    """
    from app.core.settings import get_setting

    configured = await get_setting("student_email_domain", session=session)
    if configured:
        return str(configured).strip().lower().lstrip("@")

    from app.models.institution import Institution

    row = (
        await session.execute(
            select(Institution.domain, Institution.slug).where(
                Institution.id == institution_id
            )
        )
    ).first()
    if row is None:
        raise IdentityError(f"No institution row for {institution_id!r}")
    domain, slug = row
    if domain:
        return str(domain).strip().lower().lstrip("@")
    return f"{slug}.school"


def user_id_for(local_part: str, domain: str, *, institution_id: str | None = None) -> str:
    """A deterministic, tenant-scoped user id.

    Legacy ``local@domain`` form for single-institution tenants; when an
    institution belongs to a multi-unit organization, new users get a
    tenant-namespaced UUID so the same email/roll across units cannot collide.
    """
    normalized = f"{local_part.strip().lower()}@{domain.strip().lower().lstrip('@')}"
    if institution_id is None:
        return normalized
    from uuid import NAMESPACE_DNS, uuid5

    return uuid5(NAMESPACE_DNS, f"{institution_id}:{normalized}").hex


async def _scoped_user_id(
    session: AsyncSession, local_part: str, domain: str, institution_id: str
) -> str:
    """Use tenant-namespaced IDs only when the institution has sibling units."""
    from sqlalchemy import func, select

    from app.models.institution import Institution

    org_id = (
        await session.execute(
            select(Institution.organization_id).where(Institution.id == institution_id)
        )
    ).scalar_one_or_none()
    sibling_count = 1
    if org_id is not None:
        sibling_count = (
            await session.execute(
                select(func.count(Institution.id)).where(Institution.organization_id == org_id)
            )
        ).scalar() or 1
    if sibling_count > 1:
        return user_id_for(local_part, domain, institution_id=institution_id)
    return user_id_for(local_part, domain)


async def student_identity(
    session: AsyncSession,
    roll_number: str,
    *,
    institution_id: str | None = None,
) -> tuple[str, str]:
    """The (user_id, email_domain) for a student roll number.

    Both values are tenant-scoped, so two schools can both have a student
    with roll number ``26-001`` without colliding.
    """
    if institution_id is None:
        institution_id = require_tenant_id()
    domain = await tenant_email_domain(session, institution_id)
    return await _scoped_user_id(session, roll_number, domain, institution_id), domain


async def user_email_for(
    session: AsyncSession,
    local_part: str,
    *,
    institution_id: str | None = None,
) -> str:
    """A tenant-scoped email address."""
    if institution_id is None:
        institution_id = require_tenant_id()
    domain = await tenant_email_domain(session, institution_id)
    return await _scoped_user_id(session, local_part, domain, institution_id)


def institution_name(session: AsyncSession, institution_id: str) -> Any:
    """The institution's display name. Never a literal school name."""
    from app.models.institution import Institution

    return session.execute(
        select(Institution.name).where(Institution.id == institution_id)
    )


__all__ = [
    "IdentityError",
    "NoTenantContextError",
    "institution_name",
    "require_tenant_id",
    "student_identity",
    "tenant_email_domain",
    "user_email_for",
    "user_id_for",
]
