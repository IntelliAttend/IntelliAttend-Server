"""Public ID-card verification API.

Deliberately unauthenticated: anyone holding a card can scan its QR and see the
safe identity set the platform allows. The signed token identifies the tenant and
card, so no auth context is required. Blocked, lost or reissued cards resolve to
``{"valid": false}`` because the current card row is re-checked on every scan.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.modules.idcard_platform import qr as qr_service

router = APIRouter(
    prefix="/api/v1/id-cards/public", tags=["Identity Card Verification"]
)


def _reason(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, dict):
        return str(detail.get("error_code") or "QR_INVALID")
    return "QR_INVALID"


@router.get("/verify")
async def verify_card(
    t: str = Query("", max_length=4096),
    session: AsyncSession = Depends(get_session),
):
    """Resolve a scanned QR token/URL to the safe public card details."""
    if not t.strip():
        return {"valid": False, "reason": "MISSING_TOKEN"}
    try:
        return await qr_service.resolve_public(session, t)
    except HTTPException as exc:
        return {"valid": False, "reason": _reason(exc)}


# Short verification route used only by the flower_new_one QR. It resolves to
# the exact same filtered field set as the long /verify route above; the long
# route is unchanged and keeps working for every other theme and old card.
short_router = APIRouter(prefix="/v", tags=["Identity Card Verification"])


@short_router.get("/{token}")
async def verify_short_card(
    token: str,
    session: AsyncSession = Depends(get_session),
):
    if not token.strip():
        return {"valid": False, "reason": "MISSING_TOKEN"}
    try:
        return await qr_service.resolve_short_token(session, token)
    except HTTPException as exc:
        return {"valid": False, "reason": _reason(exc)}


__all__ = ["router", "short_router"]
