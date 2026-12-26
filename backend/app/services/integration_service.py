"""IntegrationService - API keys and outbound webhooks.

The way in and the way out.

**API keys.** The incumbent has one binary WCF endpoint with the password in
a SOAP header. A public API key here is a first-class credential: it is
named, scoped, expirable, revocable, and every use is counted and audited.
The full key is shown once; only its hash is stored.

**Webhooks.** A tenant registers an endpoint for the events it cares about.
Every delivery is signed with the endpoint's secret, retried, and logged -
so a third party can integrate with us without either side guessing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.integration import ApiKey, WebhookDelivery, WebhookEndpoint

logger = logging.getLogger(__name__)

KEY_PREFIX = "iak"
KEY_BYTES = 24
SIGNATURE_HEADER = "X-IntelliAttend-Signature"


class IntegrationError(Exception):
    """Base class for integration failures."""


class ApiKeyNotFoundError(IntegrationError):
    """No API key matched."""


class ApiKeyInvalidError(IntegrationError):
    """The presented key is unknown, revoked or expired."""


def hash_key(raw_key: str) -> str:
    """SHA-256 of the full key. The key itself is never stored."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def sign_payload(secret: str, body: bytes) -> str:
    """HMAC-SHA256 of the body, hex encoded."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


class IntegrationService:
    """Stateless helpers over the integration tables."""

    # ?? API keys ???????????????????????????????????????????????
    @staticmethod
    async def create_api_key(
        *,
        name: str,
        scopes: list[str] | None = None,
        expires_at: datetime | None = None,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Mint an API key. The raw key is returned once and never stored."""
        if session is not None:
            return await IntegrationService._create_api_key_in(
                session,
                name=name,
                scopes=scopes,
                expires_at=expires_at,
                created_by=created_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await IntegrationService._create_api_key_in(
                own,
                name=name,
                scopes=scopes,
                expires_at=expires_at,
                created_by=created_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_api_key_in(
        session: AsyncSession,
        *,
        name: str,
        scopes: list[str] | None,
        expires_at: datetime | None,
        created_by: str | None,
    ) -> dict[str, Any]:
        raw = f"{KEY_PREFIX}_{secrets.token_urlsafe(KEY_BYTES)}"
        key = ApiKey(
            name=name,
            key_prefix=raw[:12],
            key_hash=hash_key(raw),
            scopes=list(scopes or []),
            is_active=True,
            expires_at=expires_at,
            created_by=created_by,
        )
        stamp_instance(key)
        session.add(key)
        await session.flush()
        return {
            "id": key.id,
            "name": key.name,
            "key": raw,
            "scopes": key.scopes,
            "expires_at": expires_at.isoformat() if expires_at else None,
        }

    @staticmethod
    async def authenticate_api_key(
        raw_key: str, *, session: AsyncSession | None = None
    ) -> dict[str, Any]:
        """Resolve a presented key to its tenant and scopes.

        Fails closed: an unknown, revoked or expired key is refused.
        """
        if session is not None:
            return await IntegrationService._authenticate_in(session, raw_key)
        factory = get_session_factory()
        async with factory() as own:
            return await IntegrationService._authenticate_in(own, raw_key)

    @staticmethod
    async def _authenticate_in(
        session: AsyncSession, raw_key: str
    ) -> dict[str, Any]:
        if not raw_key:
            raise ApiKeyInvalidError("No API key presented")
        digest = hash_key(raw_key)
        # A public API-key call has no authenticated tenant context. Look the
        # key up globally, then require it to carry an institution; the caller
        # binds that tenant before any report runs.
        stmt = scope_select(
            select(ApiKey).where(ApiKey.key_hash == digest),
            ApiKey,
            allow_no_campus=True,
        )
        key = (await session.execute(stmt)).scalar_one_or_none()
        if key is None:
            raise ApiKeyInvalidError("Unknown API key")
        if not key.is_active or key.revoked_at is not None:
            raise ApiKeyInvalidError("API key has been revoked")
        if key.expires_at is not None and key.expires_at <= datetime.now(UTC):
            raise ApiKeyInvalidError("API key has expired")
        if not key.institution_id:
            raise ApiKeyInvalidError("API key has no tenant")

        key.last_used_at = datetime.now(UTC)
        key.request_count = (key.request_count or 0) + 1
        await session.flush()
        return {
            "id": key.id,
            "name": key.name,
            "institution_id": key.institution_id,
            "scopes": list(key.scopes or []),
        }

    @staticmethod
    async def revoke_api_key(
        key_id: str, *, session: AsyncSession | None = None
    ) -> dict[str, Any]:
        if session is not None:
            return await IntegrationService._revoke_in(session, key_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await IntegrationService._revoke_in(own, key_id)
            await own.commit()
            return out

    @staticmethod
    async def _revoke_in(session: AsyncSession, key_id: str) -> dict[str, Any]:
        key = (
            await session.execute(
                scope_select(select(ApiKey).where(ApiKey.id == key_id), ApiKey)
            )
        ).scalar_one_or_none()
        if key is None:
            raise ApiKeyNotFoundError(f"No API key {key_id!r}")
        key.is_active = False
        key.revoked_at = datetime.now(UTC)
        await session.flush()
        return {"id": key.id, "is_active": False}

    # ?? webhooks ???????????????????????????????????????????????
    @staticmethod
    async def register_webhook(
        *,
        name: str,
        url: str,
        events: list[str],
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Register an endpoint. The signing secret is returned once."""
        if session is not None:
            return await IntegrationService._register_webhook_in(
                session, name=name, url=url, events=events, created_by=created_by
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await IntegrationService._register_webhook_in(
                own, name=name, url=url, events=events, created_by=created_by
            )
            await own.commit()
            return out

    @staticmethod
    async def _register_webhook_in(
        session: AsyncSession,
        *,
        name: str,
        url: str,
        events: list[str],
        created_by: str | None,
    ) -> dict[str, Any]:
        secret = secrets.token_hex(32)
        endpoint = WebhookEndpoint(
            name=name,
            url=url,
            secret=secret,
            events=list(events or []),
            is_active=True,
            created_by=created_by,
        )
        stamp_instance(endpoint)
        session.add(endpoint)
        await session.flush()
        return {
            "id": endpoint.id,
            "name": endpoint.name,
            "url": endpoint.url,
            "events": endpoint.events,
            "secret": secret,
        }

    @staticmethod
    async def deactivate_webhook(
        endpoint_id: str, *, session: AsyncSession | None = None
    ) -> dict[str, Any]:
        """Disable a webhook so delivery stops immediately (API-021)."""
        if session is not None:
            return await IntegrationService._deactivate_webhook_in(session, endpoint_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await IntegrationService._deactivate_webhook_in(own, endpoint_id)
            await own.commit()
            return out

    @staticmethod
    async def _deactivate_webhook_in(
        session: AsyncSession, endpoint_id: str
    ) -> dict[str, Any]:
        endpoint = (
            await session.execute(
                scope_select(
                    select(WebhookEndpoint).where(WebhookEndpoint.id == endpoint_id),
                    WebhookEndpoint,
                )
            )
        ).scalar_one_or_none()
        if endpoint is None:
            raise IntegrationError("Webhook endpoint not found")
        endpoint.is_active = False
        await session.flush()
        return {"id": endpoint.id, "name": endpoint.name, "is_active": False}

    @staticmethod
    async def endpoints_for_event(
        session: AsyncSession, event_type: str
    ) -> list[WebhookEndpoint]:
        stmt = scope_select(
            select(WebhookEndpoint).where(
                WebhookEndpoint.is_active.is_(True),
            ),
            WebhookEndpoint,
        )
        rows = list((await session.execute(stmt)).scalars().all())
        return [
            r
            for r in rows
            if not r.events or "*" in r.events or event_type in r.events
        ]

    @staticmethod
    async def deliver(
        session: AsyncSession,
        *,
        endpoint: WebhookEndpoint,
        event_type: str,
        payload: dict[str, Any],
        http_client: Any | None = None,
    ) -> dict[str, Any]:
        """Deliver one event to one endpoint, and record the attempt.

        The body is signed with the endpoint's secret so the receiver can
        prove it came from us and was not altered in transit.
        """
        body = json.dumps(
            {"event": event_type, "data": payload}, default=str
        ).encode("utf-8")
        signature = sign_payload(endpoint.secret, body)

        delivery = WebhookDelivery(
            endpoint_id=endpoint.id,
            event_type=event_type,
            payload={"event": event_type, "data": payload},
            status="pending",
            attempt=1,
        )
        stamp_instance(delivery)
        session.add(delivery)
        await session.flush()

        started = datetime.now(UTC)
        try:
            if http_client is None:
                import httpx

                async with httpx.AsyncClient(timeout=10.0) as client:
                    response = await client.post(
                        endpoint.url,
                        content=body,
                        headers={
                            "Content-Type": "application/json",
                            SIGNATURE_HEADER: signature,
                        },
                    )
                status_code = response.status_code
            else:
                response = await http_client.post(
                    endpoint.url,
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        SIGNATURE_HEADER: signature,
                    },
                )
                status_code = response.status_code
        except Exception as exc:
            delivery.status = "failed"
            delivery.error = f"{type(exc).__name__}: {exc}"
            delivery.duration_ms = int(
                (datetime.now(UTC) - started).total_seconds() * 1000
            )
            await session.flush()
            logger.warning(
                "webhook delivery failed endpoint=%s: %s", endpoint.id, exc
            )
            return {"id": delivery.id, "status": "failed", "error": delivery.error}

        delivery.response_status = status_code
        delivery.duration_ms = int((datetime.now(UTC) - started).total_seconds() * 1000)
        if 200 <= status_code < 300:
            delivery.status = "delivered"
            delivery.delivered_at = datetime.now(UTC)
        else:
            delivery.status = "failed"
            delivery.error = f"HTTP {status_code}"
        await session.flush()
        return {
            "id": delivery.id,
            "status": delivery.status,
            "response_status": status_code,
        }


__all__ = [
    "ApiKeyInvalidError",
    "ApiKeyNotFoundError",
    "IntegrationError",
    "IntegrationService",
    "SIGNATURE_HEADER",
    "hash_key",
    "sign_payload",
]
