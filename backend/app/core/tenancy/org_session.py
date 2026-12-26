"""Phase 2: organization-level read authority and hard read-only DB sessions."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator

from fastapi import HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import SQLAlchemyError

from app.core.authorization import SESSION_COOKIE, security_scheme
from app.core.tenancy.context import system_context
from app.core.tenancy.host import resolve_host_from_request

logger = logging.getLogger(__name__)

ALL_ORG_ROLES = ("org_owner", "org_admin", "org_finance_viewer")
WRITE_ORG_ROLES = ("org_owner", "org_admin")


@dataclass(frozen=True)
class OrgAuthContext:
    uid: str
    email: str
    organization_id: str
    org_role: str
    member_id: str


def _token_from_request(request: Any, credentials: HTTPAuthorizationCredentials | None) -> tuple[str, bool]:
    token = credentials.credentials if credentials else ""
    via_cookie = False
    if not token:
        token = request.cookies.get(SESSION_COOKIE, "")
        via_cookie = bool(token)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    if via_cookie and request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("x-ia-session") != "1":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "CSRF_HEADER_REQUIRED"},
            )
    return token, via_cookie


async def resolve_org_context(
    request: Any,
    credentials: HTTPAuthorizationCredentials | None,
    *,
    allowed_roles: tuple[str, ...] = ALL_ORG_ROLES,
) -> OrgAuthContext | None:
    """Verify Firebase + active organization_members row; None when not an org member."""
    token, _ = _token_from_request(request, credentials)
    if token.startswith("ita_"):
        return None
    from app.core.authorization import _verify_firebase_token
    from app.core.database import get_session_factory
    from app.models.organization_member import OrganizationMember
    from app.models.platform_audit import PlatformAuditEvent

    try:
        decoded = await _verify_firebase_token(token)
    except Exception:
        return None
    uid = str(decoded.get("uid") or "")
    email = str(decoded.get("email") or "").strip().lower()
    if not uid:
        return None
    host = await resolve_host_from_request(request)

    factory = get_session_factory()
    with system_context("authorize-org"):
        async with factory() as session:
            stmt = select(OrganizationMember).where(
                OrganizationMember.status == "active",
                OrganizationMember.org_role.in_(allowed_roles),
            )
            if email:
                stmt = stmt.where(
                    (OrganizationMember.firebase_uid == uid)
                    | (func.lower(OrganizationMember.email) == email)
                )
            else:
                stmt = stmt.where(OrganizationMember.firebase_uid == uid)
            try:
                members = list((await session.execute(stmt.order_by(OrganizationMember.created_at, OrganizationMember.id))).scalars().all())
            except SQLAlchemyError:
                return None

            # First-login UID backfill for pre-provisioned email memberships.
            for member in members:
                if member.firebase_uid is None and email and member.email.strip().lower() == email:
                    if host.organization_id and member.organization_id != host.organization_id:
                        continue
                    from uuid import uuid4

                    member.firebase_uid = uid
                    session.add(
                        PlatformAuditEvent(
                            id=f"pa_{uuid4().hex[:24]}",
                            actor_id=uid,
                            actor_email=email,
                            action="ORG_MEMBER_UID_BACKFILL",
                            detail={"organization_id": member.organization_id, "member_id": member.id},
                        )
                    )
                    try:
                        await session.commit()
                    except SQLAlchemyError:
                        await session.rollback()

    if host.organization_id:
        members = [m for m in members if m.organization_id == host.organization_id]
        if not members:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "TENANT_MISMATCH", "message": "Host organization does not grant access."},
            )
    eligible = [
        m for m in members
        if m.status == "active" and m.org_role in allowed_roles
        and (m.firebase_uid == uid or (email and m.email.strip().lower() == email))
    ]
    if not eligible:
        return None
    chosen = eligible[0]
    return OrgAuthContext(
        uid=uid, email=email, organization_id=chosen.organization_id,
        org_role=chosen.org_role, member_id=chosen.id,
    )


def authorize_org(
    allowed_roles: tuple[str, ...] = ALL_ORG_ROLES,
):
    """FastAPI dependency requiring an active organization-level role."""

    async def dependency(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Security(security_scheme),
    ) -> OrgAuthContext:
        ctx = await resolve_org_context(request, credentials, allowed_roles=allowed_roles)
        if ctx is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "ORG_ROLE_REQUIRED", "message": "Organization role required."},
            )
        return ctx

    return dependency


def authorize_me():
    """For /me/context only: operational user OR org-level member (finance viewer)."""

    async def dependency(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Security(security_scheme),
    ) -> tuple[str, Any]:
        from app.core.authorization import authorize

        try:
            return ("user", await authorize()(request, credentials))
        except HTTPException as exc:
            if exc.status_code not in (401, 403):
                raise
            org_ctx = await resolve_org_context(request, credentials)
            if org_ctx is not None:
                return ("org", org_ctx)
            raise

    return dependency


@asynccontextmanager
async def org_read_session(
    org_ctx: OrgAuthContext,
    requested_institution_ids: list[str] | None = None,
    *,
    endpoint: str = "",
) -> AsyncIterator[tuple[AsyncSession, list[Any], list[str]]]:
    """Yield a READ-ONLY session scoped strictly to verified org institutions.

    On PostgreSQL executes `SET LOCAL TRANSACTION READ ONLY`, so any INSERT,
    UPDATE or DELETE raises ReadOnlySqlTransaction. On SQLite (unit tests) the
    read-only guarantee is enforced by code (no write statements in this module).
    """
    from app.core.database import get_session_factory
    from app.models.institution import Institution
    from app.models.organization import Organization

    factory = get_session_factory()
    with system_context("org-overview"):
        async with factory() as session:
            org = await session.get(Organization, org_ctx.organization_id)
            if org is None or org.status != "active":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "TENANT_MISMATCH", "message": "Organization is not active."},
                )
            rows = (
                await session.execute(
                    select(Institution).where(
                        Institution.organization_id == org_ctx.organization_id,
                        Institution.status != "archived",
                    )
                )
            ).scalars().all()
            verified = list(rows)
            verified_ids = [r.id for r in verified]
            if requested_institution_ids:
                unknown = [i for i in requested_institution_ids if i not in verified_ids]
                if unknown:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={"error_code": "TENANT_MISMATCH", "message": "Institution outside organization."},
                    )
                wanted = set(requested_institution_ids)
                verified = [r for r in verified if r.id in wanted]
                verified_ids = [r.id for r in verified]

            is_postgres = session.bind is not None and session.bind.dialect.name == "postgresql"
            if is_postgres:
                await session.execute(text("SET LOCAL TRANSACTION READ ONLY"))

            logger.info(
                "org_overview_read: %s",
                endpoint,
                extra={
                    "extra_info": {
                        "org_id": org_ctx.organization_id,
                        "actor_uid": org_ctx.uid,
                        "org_role": org_ctx.org_role,
                        "institution_ids": verified_ids,
                        "endpoint": endpoint,
                        "read_only": is_postgres,
                    }
                },
            )
            try:
                yield session, verified, verified_ids
            finally:
                await session.close()


__all__ = [
    "ALL_ORG_ROLES",
    "WRITE_ORG_ROLES",
    "OrgAuthContext",
    "authorize_me",
    "authorize_org",
    "org_read_session",
    "resolve_org_context",
]
