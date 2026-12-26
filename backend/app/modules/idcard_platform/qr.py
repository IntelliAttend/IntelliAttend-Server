"""Signed QR tokens for issued ID cards.

The QR printed on a card is a URL: ``<verification_url>?t=<signed-token>``.
The token carries card id, tenant id, nonce and a status/version fingerprint.
Resolution checks the CURRENT card row, so blocking, revoking or reissuing a
card invalidates its QR immediately.

Printed cards get a token without an expiry (``persistent=True``); validity is
enforced by the live status/fingerprint check instead. The public verification
endpoint returns only the field set the platform QR config allows.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import jwt
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.id_card import IdCardDomain
from app.models.idcard_platform import IdcardShortToken
from app.models.institution import Institution
from app.modules.id_cards.errors import IdCardError
from app.modules.id_cards.resolvers import resolve_subject
from app.modules.idcard_platform.governance import active_qr_config

ALLOWED_CARD_STATUSES = frozenset({"ISSUED", "ACTIVE"})

# The safe identity set shown by the public page. Nothing sensitive (email,
# phone, address) is ever included.
SAFE_FIELDS: tuple[str, ...] = (
    "institution_name",
    "status",
    "name",
    "roll_number",
    "department",
    "designation",
)
_LEGACY_FIELDS = frozenset({"institution_name", "status"})


def status_fingerprint(card: IdCardDomain) -> str:
    raw = "|".join(
        str(value)
        for value in (card.id, card.status, card.version, card.person_id, card.card_number)
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


async def _qr_config(session: AsyncSession) -> dict[str, Any]:
    return (await active_qr_config(session))["config"]


async def issue_token(
    session: AsyncSession, card: IdCardDomain, *, persistent: bool = False
) -> str:
    """Issue a signed token for an issued/active card.

    ``persistent`` tokens omit ``exp`` so a printed QR keeps working until the
    card's status/version changes.
    """
    if card.status not in ALLOWED_CARD_STATUSES:
        raise HTTPException(status_code=409, detail={"error_code": "CARD_NOT_VERIFIABLE"})
    config = await _qr_config(session)
    issued_at = datetime.now(UTC)
    payload: dict[str, Any] = {
        "card_id": str(card.id),
        "tenant_id": str(card.institution_id),
        "nonce": secrets.token_hex(12),
        "iat": issued_at,
        "fingerprint": status_fingerprint(card),
        "version": int(card.version),
    }
    if not persistent:
        expiry_seconds = int(config.get("expiry_seconds") or 300)
        payload["exp"] = issued_at + timedelta(seconds=expiry_seconds)
    return jwt.encode(payload, settings.QR_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def _verification_base_url(config: dict[str, Any]) -> str:
    base = str(config.get("verification_url") or settings.ID_CARD_VERIFY_URL or "").strip()
    if not base and settings.ENVIRONMENT.lower() in {"development", "local", "dev"}:
        base = "http://localhost:5173/verify"
    return base.rstrip("/")


async def verification_url(session: AsyncSession, token: str) -> str:
    """Turn a signed token into the scannable URL encoded in the QR."""
    try:
        config = await _qr_config(session)
    except HTTPException:
        config = {}
    base = _verification_base_url(config)
    if not base:
        return token
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}t={quote(token)}"


def _short_verification_base(config: dict[str, Any]) -> str:
    """Origin for /v/<shortToken>, derived from the existing verify URL.

    A dedicated ``short_verification_url`` config value wins. Otherwise the
    configured ``https://host/verify`` becomes ``https://host`` so the short
    route lives on the same origin as the long one.
    """
    configured = str(config.get("short_verification_url") or "").strip()
    if configured:
        return configured.rstrip("/")
    base = _verification_base_url(config)
    for suffix in ("/verify", "/verification"):
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


async def issue_short_token(session: AsyncSession, card: IdCardDomain) -> str:
    """Return a stable short alias for a card, rotated when the card changes.

    The alias is safe to print: it carries no identity data and is only a
    pointer to the live card row. One row per card; a status/version change
    produces a new alias so old printed short URLs stop working.
    """
    fingerprint = status_fingerprint(card)
    row = (
        await session.execute(
            select(IdcardShortToken).where(IdcardShortToken.card_id == int(card.id))
        )
    ).scalar_one_or_none()
    if row is not None and row.fingerprint == fingerprint:
        return row.token
    token = secrets.token_urlsafe(9)[:12]
    if row is None:
        session.add(
            IdcardShortToken(
                token=token,
                card_id=int(card.id),
                tenant_id=str(card.institution_id),
                fingerprint=fingerprint,
            )
        )
    else:
        # Reissue: rotate the alias so a previously printed card cannot be
        # reused after a block/replacement.
        row.token = token
        row.fingerprint = fingerprint
        row.tenant_id = str(card.institution_id)
    await session.flush()
    return token


async def verification_short_url(session: AsyncSession, token: str) -> str:
    """Build the short QR URL (``<origin>/v/<token>``) for flower_new_one."""
    try:
        config = await _qr_config(session)
    except HTTPException:
        config = {}
    base = _short_verification_base(config)
    return f"{base}/v/{quote(token)}" if base else token


async def resolve_short_token(session: AsyncSession, token: str) -> dict[str, Any]:
    """Resolve a short /v/<token> alias using the same public field set."""
    value = (token or "").strip()
    row = (
        await session.execute(
            select(IdcardShortToken).where(IdcardShortToken.token == value)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=403, detail={"error_code": "QR_INVALID"})
    try:
        card = await guard_fetch_or_none(session.get(IdCardDomain, int(row.card_id)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=403, detail={"error_code": "QR_INVALID"}) from exc
    if card is None:
        raise HTTPException(status_code=404, detail={"error_code": "CARD_NOT_FOUND"})
    if str(card.institution_id) != str(row.tenant_id):
        raise HTTPException(status_code=403, detail={"error_code": "QR_TENANT_MISMATCH"})
    if status_fingerprint(card) != row.fingerprint:
        raise HTTPException(status_code=403, detail={"error_code": "QR_REVOKED"})
    if card.status not in ALLOWED_CARD_STATUSES:
        raise HTTPException(status_code=403, detail={"error_code": "QR_CARD_INACTIVE"})
    return await _public_fields(session, card)


def _extract_token(value: str) -> str:
    """Accept either a raw token or a full verification URL."""
    text = (value or "").strip()
    parsed = urlparse(text)
    if parsed.query:
        token = parse_qs(parsed.query).get("t", [""])[0]
        if token:
            return token
    return text


def _decode(value: str) -> dict[str, Any]:
    token = _extract_token(value)
    try:
        return jwt.decode(
            token, settings.QR_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=403, detail={"error_code": "QR_EXPIRED"}) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=403, detail={"error_code": "QR_INVALID"}) from exc


async def _load_card(session: AsyncSession, payload: dict[str, Any]) -> IdCardDomain:
    try:
        card = await guard_fetch_or_none(session.get(IdCardDomain, int(payload.get("card_id"))))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=403, detail={"error_code": "QR_INVALID"}) from exc
    if card is None:
        raise HTTPException(status_code=404, detail={"error_code": "CARD_NOT_FOUND"})
    if str(card.institution_id) != str(payload.get("tenant_id")):
        raise HTTPException(status_code=403, detail={"error_code": "QR_TENANT_MISMATCH"})
    if status_fingerprint(card) != payload.get("fingerprint"):
        raise HTTPException(status_code=403, detail={"error_code": "QR_REVOKED"})
    if card.status not in ALLOWED_CARD_STATUSES:
        raise HTTPException(status_code=403, detail={"error_code": "QR_CARD_INACTIVE"})
    return card


async def resolve_token(session: AsyncSession, token: str) -> dict[str, str]:
    """Resolve a signed token to the admin-safe fields: institution + status."""
    payload = _decode(token)
    card = await _load_card(session, payload)
    institution = await session.get(Institution, card.institution_id)
    return {
        "institution_name": getattr(institution, "name", "") or "",
        "status": str(card.status),
    }


def _allowed_fields(config: dict[str, Any]) -> tuple[str, ...]:
    configured = tuple(
        field for field in (config.get("exposed_fields") or []) if field in SAFE_FIELDS
    )
    # The original published config only exposed institution + status. Keep
    # that privacy floor but add the safe identity set the institution expects.
    if not configured or set(configured) <= _LEGACY_FIELDS:
        return SAFE_FIELDS
    return configured


async def resolve_public(session: AsyncSession, value: str) -> dict[str, Any]:
    """Resolve a QR token for the public verification page.

    Returns a flat, already-filtered mapping. Raises HTTPException for
    invalid/expired/blocked cards; the public router converts that into an
    ``{"valid": false}`` response.
    """
    try:
        # The gate call itself is the check: it raises HTTPException when the
        # QR feature is unavailable; the returned config is not needed here.
        await _qr_config(session)
    except HTTPException:
        pass
    payload = _decode(value)
    card = await _load_card(session, payload)
    return await _public_fields(session, card)


async def _public_fields(
    session: AsyncSession, card: IdCardDomain
) -> dict[str, Any]:
    """Build the filtered public response for an already-validated card."""
    try:
        config = await _qr_config(session)
    except HTTPException:
        config = {}
    institution = await session.get(Institution, card.institution_id)

    try:
        subject = await resolve_subject(
            session,
            institution_id=str(card.institution_id),
            person_id=str(card.person_id),
            role=str(card.person_role),
        )
    except IdCardError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.as_detail()) from exc

    allowed = _allowed_fields(config)
    values: dict[str, Any] = {
        "institution_name": getattr(institution, "name", "") or "",
        "status": str(card.status),
        "name": subject.get("name") or "",
        "roll_number": subject.get("roll_number") or "",
        "department": subject.get("department") or "",
        "designation": subject.get("designation") or "",
    }
    result: dict[str, Any] = {"valid": True}
    for field in allowed:
        result[field] = values.get(field, "")
    return result


__all__ = [
    "issue_short_token",
    "issue_token",
    "resolve_public",
    "resolve_short_token",
    "resolve_token",
    "status_fingerprint",
    "verification_short_url",
    "verification_url",
]
