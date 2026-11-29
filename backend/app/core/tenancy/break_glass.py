"""Break-glass (impersonation) boundaries.

A Super Admin may enter a tenant for support only through a logged,
time-boxed session. While such a session is active, financial mutations are
refused: the operator can look, but cannot silently move money or rewrite the
audit record. The guard is explicit so it can be mounted only where needed.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory


def gated_no_impersonation():
    async def _guard(
        request: Request, ctx: AuthContext = Depends(authorize())
    ) -> AuthContext:
        session_id = request.headers.get("x-impersonation-session")
        if not session_id or request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return ctx

        from app.core.tenancy.context import get_required_tenant
        from app.models.platform_audit import PlatformAuditEvent

        tctx = get_required_tenant()
        factory = get_session_factory()
        async with factory() as session:
            query = select(PlatformAuditEvent).where(
                PlatformAuditEvent.id == session_id,
                PlatformAuditEvent.action.in_(["SUPPORT_OPENED", "BREAK_GLASS_STARTED"]),
            )
            # A session opened for tenant A must not restrict tenant B.
            if tctx is not None and tctx.tenant_id:
                query = query.where(
                    PlatformAuditEvent.institution_id == tctx.tenant_id
                )
            row = (await session.execute(query)).scalar_one_or_none()
            if row is not None:
                # A matching SUPPORT_CLOSED event ends the session immediately.
                closed = (
                    await session.execute(
                        select(PlatformAuditEvent.id).where(
                            PlatformAuditEvent.action == "SUPPORT_CLOSED",
                            PlatformAuditEvent.detail["session_id"].astext == session_id,
                        )
                    )
                ).scalar_one_or_none()
                if closed is not None:
                    row = None

        if row is not None:
            detail = row.detail or {}
            if isinstance(detail, str):
                import json

                try:
                    detail = json.loads(detail)
                except Exception:
                    detail = {}
            expires_raw = detail.get("expires_at")
            if expires_raw:
                try:
                    expires = datetime.fromisoformat(expires_raw)
                    if expires.tzinfo is None:
                        expires = expires.replace(tzinfo=UTC)
                    if expires <= datetime.now(UTC):
                        return ctx  # expired session no longer restricts
                except Exception:
                    pass
            raise HTTPException(
                status_code=403,
                detail={
                    "error_code": "IMPERSONATION_MUTATION_BLOCKED",
                    "message": "Financial mutations are disabled during a support session.",
                },
            )
        return ctx

    return _guard


__all__ = ["gated_no_impersonation"]
