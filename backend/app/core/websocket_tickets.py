"""Role-preserving WebSocket tickets (QE-002).

Contract
--------
* Issuance requires a normally authenticated principal (Firebase user or
  platform admin via ``authorize()``). API-token principals may not mint
  tickets (they have no Firebase uid to bind redemption to).
* A ticket is bound to: the principal (user_id + firebase uid), the
  caller's ACTUAL role, the caller's tenant (``""`` for platform), a
  purpose (``web`` | ``board``), an optional session, and an expiry.
  Tickets are never hard-coded to the board role.
* ``purpose="board"`` additionally requires role board/smartboard or the
  SMARTBOARD_DISPATCH permission — same gate the legacy endpoint had.
* Tickets are stored in Redis with a 120s TTL and redeemed with GETDEL
  (single-use). The payload also carries ``exp`` so redemption can reject
  expired tickets even if Redis TTL handling changes.
* Redemption (unified_ws) re-resolves the principal from the database and
  requires role + tenant to still match the ticket — a role revocation
  between issuance and connect therefore fails closed.
* Legacy tickets (pre-v2 payloads without ``purpose``/``exp``) are
  accepted ONLY as board tickets (they were only ever issued as such)
  and only on board/session endpoints, during migration.
* Long-lived bearer tokens are NEVER accepted in WebSocket URLs. The
  AdminPanel must send ``purpose: "web"`` when it flips
  ``VITE_WS_AUTH=ticket``; until the backend deploys alongside it, web
  clients keep their existing transport (coordinated rollout — see
  docs/security remediation notes).
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

TICKET_TTL_SECONDS = 120
PURPOSE_WEB = "web"
PURPOSE_BOARD = "board"
_VALID_PURPOSES = (PURPOSE_WEB, PURPOSE_BOARD)


class TicketError(ValueError):
    """Ticket validation failure with a stable machine-readable code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def can_request_purpose(ctx: Any, purpose: str) -> bool:
    """Whether this authenticated principal may mint a ticket for purpose."""
    role = getattr(ctx, "role", "") or ""
    if role == "api_token" or not getattr(ctx, "uid", None):
        return False
    if purpose == PURPOSE_WEB:
        return True
    if purpose == PURPOSE_BOARD:
        if role in ("board", "smartboard"):
            return True
        from app.core.rbac.permissions import Permission

        return Permission.SMARTBOARD_DISPATCH in (getattr(ctx, "permissions", []) or [])
    return False


def build_ticket(ctx: Any, purpose: str, session_id: str | None, *, now: float | None = None) -> tuple[str, dict[str, Any]]:
    """Mint a ticket value + payload bound to ctx's real role/tenant."""
    if purpose not in _VALID_PURPOSES:
        raise TicketError("PURPOSE_INVALID")
    ticket = uuid.uuid4().hex
    ts = time.time() if now is None else now
    payload: dict[str, Any] = {
        "v": 2,
        "user_id": getattr(ctx, "user_id", "") or "",
        "uid": getattr(ctx, "uid", "") or "",
        "role": getattr(ctx, "role", "") or "",
        "tenant_id": getattr(ctx, "institution_id", "") or "",
        "purpose": purpose,
        "session_id": session_id or "",
        "exp": int(ts) + TICKET_TTL_SECONDS,
    }
    if purpose == PURPOSE_BOARD:
        payload["board_id"] = payload["user_id"]
    return ticket, payload


def encode_ticket(payload: dict[str, Any]) -> str:
    return json.dumps(payload)


def validate_ticket_payload(payload: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """Validate a redeemed payload. Returns a normalized copy.

    Raises TicketError with codes: TICKET_EXPIRED, TICKET_MALFORMED,
    PURPOSE_INVALID, TICKET_UNSUPPORTED (non-board legacy).
    """
    if not isinstance(payload, dict):
        raise TicketError("TICKET_MALFORMED")
    ts = time.time() if now is None else now

    if payload.get("v") != 2:
        # Legacy transition: board-only tickets minted by the old endpoints.
        if payload.get("role") in ("board", "smartboard"):
            return {
                **payload,
                "purpose": PURPOSE_BOARD,
                "tenant_id": payload.get("tenant_id", ""),
                "legacy": True,
            }
        raise TicketError("TICKET_UNSUPPORTED")

    purpose = payload.get("purpose")
    if purpose not in _VALID_PURPOSES:
        raise TicketError("PURPOSE_INVALID")
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)):
        raise TicketError("TICKET_MALFORMED")
    if ts > float(exp):
        raise TicketError("TICKET_EXPIRED")
    if not payload.get("user_id") or not payload.get("role"):
        raise TicketError("TICKET_MALFORMED")
    return payload
