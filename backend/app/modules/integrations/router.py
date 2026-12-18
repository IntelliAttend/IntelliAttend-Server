"""Integrations API - webhooks, API keys, and the public read API.

  POST /api/v1/integrations/webhooks          register an endpoint
  GET  /api/v1/integrations/webhooks          list endpoints
  POST /api/v1/integrations/api-keys         mint an API key
  GET  /api/v1/integrations/api-keys         list keys
  DELETE /api/v1/integrations/api-keys/{id}  revoke a key

  GET  /api/v1/public/v1/reports/{code}      run a report with an API key
  GET  /api/v1/public/v1/students            list students with an API key

The public API is a separate surface with its own credential. It never
shares the session cookie path, and it is scoped by the key's own scopes.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.report_engine import ReportEngine, ReportError
from app.services.integration_service import (
    ApiKeyInvalidError,
    IntegrationError,
    IntegrationService,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/integrations", tags=["Integrations"])
public_router = APIRouter(prefix="/api/v1/public/v1", tags=["Public API"])


class WebhookCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=8, max_length=500)
    events: list[str] = Field(default_factory=list)


class ApiKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=list)
    expires_in_days: int | None = Field(None, ge=1, le=3650)


async def _require_key(
    x_api_key: str = Header(..., alias="X-API-Key"),
) -> dict:
    """Authenticate the public API by its key. Fails closed."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await IntegrationService.authenticate_api_key(x_api_key, session=session)
        except ApiKeyInvalidError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
            ) from exc


@router.post("/webhooks")
async def register_webhook(
    body: WebhookCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.INTEGRATION_MANAGE])),
):
    try:
        return await IntegrationService.register_webhook(
            name=body.name, url=body.url, events=body.events, created_by=ctx.user_id
        )
    except IntegrationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/webhooks/{endpoint_id}")
async def deactivate_webhook(
    endpoint_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.INTEGRATION_MANAGE])),
):
    """API-021: stop delivery without deleting the endpoint configuration."""
    try:
        return await IntegrationService.deactivate_webhook(endpoint_id)
    except IntegrationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/webhooks")
async def list_webhooks(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.INTEGRATION_VIEW])),
):
    from sqlalchemy import select

    from app.core.tenancy.repository import scope_select
    from app.models.integration import WebhookEndpoint

    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                scope_select(
                    select(WebhookEndpoint).where(WebhookEndpoint.is_active.is_(True)),
                    WebhookEndpoint,
                )
            )
        ).scalars().all()
    return {
        "items": [
            {
                "id": r.id,
                "name": r.name,
                "url": r.url,
                "events": r.events,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.post("/api-keys")
async def create_api_key(
    body: ApiKeyCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.INTEGRATION_MANAGE])),
):
    from datetime import timedelta

    from app.core.time import utc_now

    expires_at = (
        utc_now() + timedelta(days=body.expires_in_days) if body.expires_in_days else None
    )
    try:
        return await IntegrationService.create_api_key(
            name=body.name,
            scopes=body.scopes,
            expires_at=expires_at,
            created_by=ctx.user_id,
        )
    except IntegrationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api-keys")
async def list_api_keys(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.INTEGRATION_VIEW])),
):
    from sqlalchemy import select

    from app.core.tenancy.repository import scope_select
    from app.models.integration import ApiKey

    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                scope_select(select(ApiKey), ApiKey)
            )
        ).scalars().all()
    return {
        "items": [
            {
                "id": r.id,
                "name": r.name,
                "key_prefix": r.key_prefix,
                "scopes": r.scopes,
                "is_active": r.is_active,
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                "request_count": r.request_count,
                "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
            }
            for r in rows
        ]
    }


@router.delete("/api-keys/{key_id}")
async def revoke_api_key(
    key_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.INTEGRATION_MANAGE])),
):
    try:
        return await IntegrationService.revoke_api_key(key_id)
    except IntegrationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _require_scope(key: dict, scope: str) -> None:
    """API-021: a valid key with no matching scope must not reach the handler."""
    scopes = set(key.get("scopes") or [])
    if scope not in scopes and "admin" not in scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"API key is missing required scope {scope!r}",
        )


def _bind_key_tenant(key: dict) -> None:
    """Bind the request to the key's own tenant before any scoped query."""
    from app.core.tenancy.context import TenantContext, set_tenant_context

    tenant = key.get("institution_id")
    if not tenant:
        raise HTTPException(status_code=403, detail="API key has no tenant")
    set_tenant_context(
        TenantContext(tenant_id=tenant, user_id=key.get("id", ""), role="integration")
    )


@public_router.get("/reports/{code}")
async def public_report(
    code: str,
    fmt: str = Query("json", description="json | csv | xlsx | html"),
    key: dict = Depends(_require_key),
):
    """Run a report through the public API.

    API-021: the key's scopes AND its tenant are enforced here; the report
    engine then applies that tenant scope to its own queries.
    """
    _require_scope(key, "report:read")
    _bind_key_tenant(key)
    factory = get_session_factory()
    async with factory() as session:
        try:
            if fmt == "json":
                return await ReportEngine.run(code, session=session)
            content, content_type = await ReportEngine.render(code, fmt=fmt, session=session)
        except ReportError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    from fastapi import Response

    return Response(content=content, media_type=content_type)


@public_router.get("/students")
async def public_students(
    limit: int = Query(100, ge=1, le=1000),
    key: dict = Depends(_require_key),
):
    """The student list, for an integrator with the students:read scope."""
    _require_scope(key, "students:read")
    _bind_key_tenant(key)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ReportEngine.run(
                "student.roster", limit=limit, session=session
            )
        except ReportError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
