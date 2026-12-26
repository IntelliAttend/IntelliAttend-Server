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
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HostResolution:
    """What a request's Host header resolves to."""

    organization_id: str | None = None
    institution_id: str | None = None
    source: str = "none"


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


async def _resolve_host(hostname: str, session: AsyncSession) -> HostResolution:
    """Order: organization domain → institution domain → org slug → institution slug."""
    from app.core.config import settings
    from app.models.institution import Institution
    from app.models.institution_domain import InstitutionDomain
    from app.models.organization import Organization
    from app.models.organization_domain import OrganizationDomain

    by_org_domain = (
        await session.execute(
            select(OrganizationDomain.organization_id).where(
                OrganizationDomain.domain == hostname
            )
        )
    ).scalars().first()
    if isinstance(by_org_domain, str) and by_org_domain:
        return HostResolution(organization_id=by_org_domain, source="organization_domain")

    by_inst_domain = (
        await session.execute(
            select(InstitutionDomain.institution_id).where(
                InstitutionDomain.domain == hostname
            )
        )
    ).scalars().first()
    if isinstance(by_inst_domain, str) and by_inst_domain:
        inst = (
            await session.execute(
                select(Institution.organization_id).where(Institution.id == by_inst_domain)
            )
        ).scalar_one_or_none()
        return HostResolution(
            organization_id=str(inst) if inst else None,
            institution_id=str(by_inst_domain),
            source="institution_domain",
        )

    suffixes = list(settings.ALLOWED_TENANT_HOST_SUFFIXES)
    if not suffixes:
        suffixes = [str(settings.TENANT_BASE_DOMAIN or "intelliattend.app")]
    suffixes = [s.strip().lower().lstrip(".") for s in suffixes if s]
    if not any(hostname == s or hostname.endswith(f".{s}") for s in suffixes):
        return HostResolution()

    first_label = hostname.split(".", 1)[0]
    by_org_slug = (
        await session.execute(
            select(Organization.id).where(Organization.slug == first_label)
        )
    ).scalars().first()
    if by_org_slug:
        return HostResolution(organization_id=str(by_org_slug), source="organization_slug")

    by_inst_slug = (
        await session.execute(
            select(Institution.id, Institution.organization_id).where(
                Institution.slug == first_label
            )
        )
    ).first()
    if by_inst_slug:
        inst_id, org_id = by_inst_slug
        return HostResolution(
            organization_id=str(org_id) if org_id else None,
            institution_id=str(inst_id),
            source="institution_slug",
        )
    return HostResolution()


async def resolve_host(
    host: str | None, session: AsyncSession | None = None
) -> HostResolution:
    """Resolve an org and/or institution from a hostname."""
    hostname = _normalise(host)
    if not hostname or hostname.split(":", 1)[0] in {
        "localhost", "testserver", "127.0.0.1", "::1"
    }:
        return HostResolution()
    if session is not None:
        return await _resolve_host(hostname, session)
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as own:
        return await _resolve_host(hostname, own)


async def resolve_host_from_request(request) -> HostResolution:
    """Resolve org/institution from the request's Host/X-Forwarded-Host/Origin headers.

    On a shared cloudflared API gateway host, prefer a non-gateway
    X-Forwarded-Host, then fall back to the Origin hostname. Both candidates
    go through resolve_host(), which only accepts DB-registered domains or an
    allowed-base-domain slug — spoofed origins resolve to HostResolution().
    """
    from app.core.config import settings

    host = _normalise(request.headers.get("host"))
    forwarded = _normalise(request.headers.get("x-forwarded-host"))
    gateway_hosts = {h.strip().lower() for h in settings.SHARED_API_GATEWAY_HOSTS}

    if host in gateway_hosts:
        candidate = forwarded if forwarded and forwarded not in gateway_hosts else None
        if not candidate:
            candidate = _normalise(request.headers.get("origin"))
        if not candidate:
            return HostResolution()
    else:
        candidate = host or forwarded

    try:
        return await resolve_host(candidate)
    except Exception as exc:
        # Legacy/test databases may not have the org domain tables yet.
        logger.debug("Host resolution skipped (%s)", exc)
        return HostResolution()


__all__ = [
    "HostResolution",
    "resolve_host",
    "resolve_host_from_request",
    "tenant_from_host",
    "tenant_from_request",
    "tenant_hostname",
]
