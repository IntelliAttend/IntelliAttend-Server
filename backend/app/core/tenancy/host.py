"""Resolve the tenant a request belongs to by its hostname.

The platform model (MULTITENANCY D8) is that a tenant is addressed by
hostname: ``mrcet.intelliattend.app`` is one school,
``someotherschool.intelliattend.app`` is another.

That is what makes it possible to answer pre-login questions - "does this
account exist?" - without that question spanning every tenant. Without a
hostname there is no tenant to scope the answer to, so the answer is
"unknown" rather than "yes, and here is their school".
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


def _normalise(host: str | None) -> str | None:
    if not host:
        return None
    cleaned = host.strip().lower()
    if "://" in cleaned:
        cleaned = cleaned.split("://", 1)[1]
    cleaned = cleaned.split("/", 1)[0]
    if "@" in cleaned:
        cleaned = cleaned.split("@", 1)[1]
    if ":" in cleaned:
        cleaned = cleaned.split(":", 1)[0]
    return cleaned or None


async def tenant_from_host(
    host: str | None, session: AsyncSession | None = None
) -> str | None:
    """The institution id a hostname belongs to, or None.

    Resolution order:
      1. ``institution_domains.domain`` - the registered hostname;
      2. ``institutions.slug`` - the first label of the hostname, so
         ``myschool.intelliattend.app`` resolves when ``myschool`` is the
         tenant's slug.
    """
    hostname = _normalise(host)
    if not hostname:
        return None

    from app.core.database import get_session_factory
    from app.models.institution import Institution
    from app.models.institution_domain import InstitutionDomain

    if session is not None:
        return await _resolve(hostname, session)

    factory = get_session_factory()
    async with factory() as own:
        return await _resolve(hostname, own)


async def _resolve(hostname: str, session: AsyncSession) -> str | None:
    from app.models.institution import Institution
    from app.models.institution_domain import InstitutionDomain

    by_domain = (
        await session.execute(
            select(InstitutionDomain.institution_id).where(
                InstitutionDomain.domain == hostname
            )
        )
    ).scalars().first()
    if by_domain:
        return str(by_domain)

    from app.core.config import settings

    suffixes = list(settings.ALLOWED_TENANT_HOST_SUFFIXES)
    if not suffixes:
        suffixes = [str(settings.TENANT_BASE_DOMAIN or "intelliattend.app")]
    suffixes = [s.strip().lower().lstrip(".") for s in suffixes if s]
    if not any(hostname == s or hostname.endswith(f".{s}") for s in suffixes):
        logger.warning("Host %r is not an allowed tenant domain", hostname)
        return None

    first_label = hostname.split(".", 1)[0]
    by_slug = (
        await session.execute(
            select(Institution.id).where(Institution.slug == first_label)
        )
    ).scalars().first()
    if by_slug:
        return str(by_slug)

    logger.debug("No tenant for host %r", hostname)
    return None


async def tenant_from_request(request) -> str | None:
    """The tenant a request belongs to, from its Host header."""
    host = request.headers.get("host") or request.headers.get("x-forwarded-host")
    return await tenant_from_host(host)


def tenant_hostname(slug: str) -> str:
    """The default public hostname for a tenant: `<slug>.<base domain>`."""
    from app.core.config import settings

    base = str(settings.TENANT_BASE_DOMAIN or "intelliattend.app").strip().strip(".")
    return f"{slug.strip().lower()}.{base}"


__all__ = ["tenant_from_host", "tenant_from_request", "tenant_hostname"]
