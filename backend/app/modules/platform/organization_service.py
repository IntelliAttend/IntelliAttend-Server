"""Phase 1: platform-managed Organization shell, domains and members."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.tenancy.host import tenant_hostname

_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{2,99}$")
_ORG_ROLES = frozenset({"org_owner", "org_admin", "org_finance_viewer"})


def _audit(
    session: Any,
    *,
    actor_id: str,
    actor_email: str | None,
    action: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """Attach a PlatformAuditEvent to the current transaction.

    Required by `enforce_platform_audit` on real PostgreSQL for every
    platform-context mutation.
    """
    from uuid import uuid4

    from app.models.platform_audit import PlatformAuditEvent

    session.add(
        PlatformAuditEvent(
            id=f"pa_{uuid4().hex[:24]}",
            actor_id=actor_id,
            actor_email=actor_email,
            action=action,
            detail=detail or {},
        )
    )


def _validate_slug(slug: str) -> str:
    value = slug.strip().lower()
    if not _SLUG_RE.match(value):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_ORG_SLUG"})
    return value


async def create_organization(
    session: Any,
    *,
    name: str,
    slug: str,
    plan: str | None = None,
    actor_id: str,
    actor_email: str | None,
) -> dict[str, Any]:
    from app.models.organization import Organization

    clean_slug = _validate_slug(slug)
    if (await session.execute(select(Organization.id).where(Organization.slug == clean_slug))).first():
        raise HTTPException(status_code=409, detail={"error_code": "ORG_SLUG_TAKEN"})
    now = datetime.now(UTC)
    org = Organization(
        id=f"org_{uuid.uuid4().hex[:40]}",
        name=name.strip(),
        slug=clean_slug,
        plan=plan,
        status="active",
        created_at=now,
        updated_at=now,
    )
    session.add(org)
    _audit(session, actor_id=actor_id, actor_email=actor_email, action="ORG_CREATED",
           detail={"organization_id": org.id, "slug": org.slug})
    await session.commit()
    await session.refresh(org)
    return _serialize_org(org)


async def list_organizations(session: Any) -> list[dict[str, Any]]:
    from app.models.organization import Organization

    rows = (await session.execute(select(Organization).order_by(Organization.name))).scalars().all()
    return [_serialize_org(r) for r in rows]


async def get_organization(session: Any, organization_id: str) -> dict[str, Any]:
    from app.models.organization import Organization

    org = await session.get(Organization, organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail={"error_code": "ORG_NOT_FOUND"})
    return _serialize_org(org)


async def add_organization_domain(
    session: Any, *, organization_id: str, domain: str, is_primary: bool = False,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    from app.models.organization import Organization
    from app.models.organization_domain import OrganizationDomain

    if await session.get(Organization, organization_id) is None:
        raise HTTPException(status_code=404, detail={"error_code": "ORG_NOT_FOUND"})
    clean = domain.strip().lower().rstrip(".")
    if not clean or " " in clean or "/" in clean:
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_ORG_DOMAIN"})
    exists = (
        await session.execute(
            select(OrganizationDomain.id).where(OrganizationDomain.domain == clean)
        )
    ).first()
    if exists:
        raise HTTPException(status_code=409, detail={"error_code": "ORG_DOMAIN_TAKEN"})
    row = OrganizationDomain(
        id=f"orgdom_{uuid.uuid4().hex[:40]}",
        organization_id=organization_id,
        domain=clean,
        is_primary=is_primary,
        created_at=datetime.now(UTC),
    )
    session.add(row)
    _audit(session, actor_id=actor_id, actor_email=actor_email, action="ORG_DOMAIN_ADDED",
           detail={"organization_id": organization_id, "domain": clean})
    await session.commit()
    await session.refresh(row)
    return {"id": row.id, "organization_id": row.organization_id, "domain": row.domain, "is_primary": row.is_primary}


async def list_organization_domains(session: Any, organization_id: str) -> list[dict[str, Any]]:
    from app.models.organization_domain import OrganizationDomain

    rows = (
        await session.execute(
            select(OrganizationDomain).where(OrganizationDomain.organization_id == organization_id)
        )
    ).scalars().all()
    return [{"id": r.id, "domain": r.domain, "is_primary": r.is_primary} for r in rows]


async def remove_organization_domain(
    session: Any, *, organization_id: str, domain_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, str]:
    from app.models.organization_domain import OrganizationDomain

    row = await session.get(OrganizationDomain, domain_id)
    if row is None or row.organization_id != organization_id:
        raise HTTPException(status_code=404, detail={"error_code": "ORG_DOMAIN_NOT_FOUND"})
    await session.delete(row)
    _audit(session, actor_id=actor_id, actor_email=actor_email, action="ORG_DOMAIN_REMOVED",
           detail={"organization_id": organization_id, "domain_id": domain_id})
    await session.commit()
    return {"status": "ok"}


async def add_organization_member(
    session: Any,
    *,
    organization_id: str,
    email: str,
    org_role: str,
    firebase_uid: str | None = None,
    actor_id: str,
    actor_email: str | None,
) -> dict[str, Any]:
    from app.models.organization import Organization
    from app.models.organization_member import OrganizationMember

    if await session.get(Organization, organization_id) is None:
        raise HTTPException(status_code=404, detail={"error_code": "ORG_NOT_FOUND"})
    if org_role not in _ORG_ROLES:
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_ORG_ROLE"})
    clean_email = email.strip().lower()
    if "@" not in clean_email:
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_EMAIL"})
    dup = (
        await session.execute(
            select(OrganizationMember.id).where(
                OrganizationMember.organization_id == organization_id,
                func.lower(OrganizationMember.email) == clean_email,
            )
        )
    ).first()
    if dup:
        raise HTTPException(status_code=409, detail={"error_code": "ORG_MEMBER_EXISTS"})
    now = datetime.now(UTC)
    row = OrganizationMember(
        id=f"orgmem_{uuid.uuid4().hex[:40]}",
        organization_id=organization_id,
        email=clean_email,
        firebase_uid=firebase_uid or None,
        org_role=org_role,
        status="active",
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    _audit(session, actor_id=actor_id, actor_email=actor_email, action="ORG_MEMBER_ADDED",
           detail={"organization_id": organization_id, "member_id": row.id, "org_role": org_role})
    await session.commit()
    await session.refresh(row)
    return _serialize_member(row)


async def list_organization_members(session: Any, organization_id: str) -> list[dict[str, Any]]:
    from app.models.organization_member import OrganizationMember

    rows = (
        await session.execute(
            select(OrganizationMember).where(OrganizationMember.organization_id == organization_id)
        )
    ).scalars().all()
    return [_serialize_member(r) for r in rows]


async def update_organization_member(
    session: Any, *, organization_id: str, member_id: str, org_role: str | None, status: str | None,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    from app.models.organization_member import OrganizationMember

    row = await session.get(OrganizationMember, member_id)
    if row is None or row.organization_id != organization_id:
        raise HTTPException(status_code=404, detail={"error_code": "ORG_MEMBER_NOT_FOUND"})
    if org_role is not None:
        if org_role not in _ORG_ROLES:
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_ORG_ROLE"})
        row.org_role = org_role
    if status is not None:
        if status not in ("active", "suspended", "revoked"):
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_ORG_MEMBER_STATUS"})
        row.status = status
    row.updated_at = datetime.now(UTC)
    _audit(session, actor_id=actor_id, actor_email=actor_email, action="ORG_MEMBER_UPDATED",
           detail={"organization_id": organization_id, "member_id": member_id})
    await session.commit()
    await session.refresh(row)
    return _serialize_member(row)


async def remove_organization_member(
    session: Any, *, organization_id: str, member_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, str]:
    from app.models.organization_member import OrganizationMember

    row = await session.get(OrganizationMember, member_id)
    if row is None or row.organization_id != organization_id:
        raise HTTPException(status_code=404, detail={"error_code": "ORG_MEMBER_NOT_FOUND"})
    await session.delete(row)
    _audit(session, actor_id=actor_id, actor_email=actor_email, action="ORG_MEMBER_REMOVED",
           detail={"organization_id": organization_id, "member_id": member_id})
    await session.commit()
    return {"status": "ok"}


async def create_institution_under_organization(
    session: Any,
    *,
    organization_id: str,
    name: str,
    slug: str,
    timezone: str,
    plan: str | None = None,
    modules: list[str] | None = None,
    unit_type: str,
    institution_type: str,
    actor_id: str,
    actor_email: str | None,
) -> dict[str, Any]:
    from app.models.institution import Institution
    from app.models.organization import Organization

    if await session.get(Organization, organization_id) is None:
        raise HTTPException(status_code=404, detail={"error_code": "ORG_NOT_FOUND"})
    if unit_type not in ("academic", "central"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_UNIT_TYPE"})
    if institution_type not in ("k12", "college", "university", "coaching", "central"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_INSTITUTION_TYPE"})

    from app.modules.platform import service as platform_service

    result = await platform_service.create_institution(
        session, name=name, slug=slug, timezone=timezone, plan=plan,
        modules=modules, actor_id=actor_id, actor_email=actor_email,
    )
    inst = await session.get(Institution, slug)
    if inst is not None:
        inst.organization_id = organization_id
        inst.unit_type = unit_type
        inst.institution_type = institution_type
        _audit(session, actor_id=actor_id, actor_email=actor_email, action="ORG_INSTITUTION_LINKED",
               detail={"organization_id": organization_id, "institution_id": inst.id, "unit_type": unit_type})
        await session.commit()
    result["organization_id"] = organization_id
    result["unit_type"] = unit_type
    result["institution_type"] = institution_type
    return result


def _serialize_org(org: Any) -> dict[str, Any]:
    return {
        "id": org.id,
        "name": org.name,
        "slug": org.slug,
        "status": org.status,
        "plan": org.plan,
    }


def _serialize_member(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "organization_id": row.organization_id,
        "email": row.email,
        "firebase_uid": row.firebase_uid,
        "org_role": row.org_role,
        "status": row.status,
    }


__all__ = [
    "add_organization_domain",
    "add_organization_member",
    "create_institution_under_organization",
    "create_organization",
    "get_organization",
    "list_organization_domains",
    "list_organization_members",
    "list_organizations",
    "remove_organization_domain",
    "remove_organization_member",
    "update_organization_member",
    "tenant_hostname",
]
