"""SmartBoard host-security posture ingestion and admin alert endpoints.

Implements `docs/HOST_SECURITY_CONTRACT.md` (v1):
board → durable queue → POST /api/v1/board/security/events → PostgreSQL
(tenant-isolated) → WS admin_heatmap → AdminPanel dashboard.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.constants import UserRole
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.lifecycle_gate import assert_tenant_live
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.time import utc_now
from app.models.board_profile import BoardProfile
from app.models.board_security_event import BoardSecurityEvent
from app.models.department import Room
from app.schemas.board_security_schema import (
    BoardSecurityEventResponse,
    SecurityEventsRequest,
    SecurityPolicyResponse,
)
from app.services.system.websocket_manager import manager as ws_manager

logger = logging.getLogger(__name__)
router = APIRouter()

DEFAULT_POLICY = SecurityPolicyResponse()


def _require_board(ctx: AuthContext) -> None:
    if getattr(ctx, "role", "") != UserRole.BOARD:
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": "BOARD_ONLY",
                "message": "Only a SmartBoard account may report host security posture.",
            },
        )


def format_event_location(room: Any | None, evidence: dict[str, Any]) -> str | None:
    """Server-owned location label; never trusts client-supplied campus/room."""
    parts: list[str] = []
    if room is not None:
        campus_bits = [str(v) for v in (room.building, room.floor, room.room_number) if v]
        if campus_bits:
            parts.append(" / ".join(campus_bits))
    mount = evidence.get("mount_path")
    relative = evidence.get("relative_path")
    if mount or relative:
        parts.append(f"{mount or ''}{relative or ''}")
    return " · ".join(parts) if parts else None


def _event_timestamp(ms: int | None, received: datetime) -> datetime:
    if ms is None or ms <= 0:
        return received
    try:
        return datetime.fromtimestamp(ms / 1000, tz=received.tzinfo)
    except (OverflowError, OSError, ValueError):
        return received


@router.post("/api/v1/board/security/events")
async def ingest_board_security_events(
    body: SecurityEventsRequest,
    ctx: AuthContext = Depends(authorize()),
) -> dict[str, Any]:
    """Idempotent batch ingestion; returns acked event IDs for board queue cleanup."""
    _require_board(ctx)
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="Board has no institution context")
    await assert_tenant_live(ctx.institution_id)

    received_at = utc_now()
    factory = get_session_factory()
    acked_ids: list[str] = []
    new_critical: list[dict[str, Any]] = []

    async with factory() as session:
        stmt = scope_select(select(BoardProfile), BoardProfile).where(
            BoardProfile.user_id == ctx.user_id
        )
        bp = guard_fetch_or_none((await session.execute(stmt)).scalar_one_or_none())
        if bp is None:
            raise HTTPException(status_code=404, detail="Board profile not found")

        room = None
        if getattr(bp, "room_id", None):
            room_stmt = scope_select(select(Room), Room).where(Room.id == bp.room_id)
            room = guard_fetch_or_none((await session.execute(room_stmt)).scalar_one_or_none())

        existing = set(
            (await session.execute(
                scope_select(select(BoardSecurityEvent.event_id), BoardSecurityEvent).where(
                    BoardSecurityEvent.board_id == ctx.user_id
                )
            )).scalars().all()
        )
        for item in body.events:
            source = "usb" if item.evidence.get("source") == "usb" else "host"
            location = format_event_location(room, item.evidence)
            if item.event_id not in existing:
                session.add(
                    BoardSecurityEvent(
                        institution_id=ctx.institution_id,
                        board_profile_id=bp.id,
                        board_id=ctx.user_id,
                        event_id=item.event_id,
                        event_type=item.event_type,
                        risk_level=item.risk_level,
                        evidence=item.evidence,
                        source=source,
                        location=location,
                        usb_drive_label=item.evidence.get("volume_label"),
                        detected_at=_event_timestamp(item.detected_at_ms, received_at),
                        received_at=received_at,
                    )
                )
                existing.add(item.event_id)
                if item.risk_level == "critical":
                    new_critical.append({**item.model_dump(), "source": source, "location": location})
            acked_ids.append(item.event_id)

        posture = body.posture
        if posture is not None:
            bp.security_posture = posture.model_dump()
            bp.security_risk_level = posture.risk_level
            checked_at = _event_timestamp(posture.checked_at_ms, received_at)
            bp.security_checked_at = checked_at
            enabled_av = [p for p in posture.av_products if p.enabled]
            bp.av_product = enabled_av[0].name if enabled_av else None
            bp.av_enabled = bool(enabled_av)
            bp.av_up_to_date = bool(enabled_av) and all(p.up_to_date for p in enabled_av)
            bp.secure_boot = posture.secure_boot
            bp.firewall_enabled = posture.firewall_enabled
        await session.commit()

    # Real-time dashboard alert; never fail ingestion on a WebSocket/Redis blip.
    if new_critical:
        try:
            await ws_manager.broadcast_to_global(
                "admin_heatmap",
                {
                    "type": "board.security.alert",
                    "board_id": ctx.user_id,
                    "risk_level": "critical",
                    "events": new_critical,
                    "received_at": received_at.isoformat(),
                },
            )
        except Exception as exc:
            logger.warning("WS board.security.alert broadcast failed: %s", exc)

    return {
        "status": "success",
        "acked_event_ids": acked_ids,
        "policy": DEFAULT_POLICY.model_dump(),
    }


@router.get("/api/v1/board/security/policy", response_model=SecurityPolicyResponse)
async def get_board_security_policy(
    ctx: AuthContext = Depends(authorize()),
) -> SecurityPolicyResponse:
    _require_board(ctx)
    return DEFAULT_POLICY


@router.get(
    "/api/v1/admin/security/board-events",
    response_model=list[BoardSecurityEventResponse],
)
async def list_board_security_events(
    board_id: str | None = Query(default=None, max_length=128),
    risk_level: str | None = Query(default=None, max_length=16),
    source: str | None = Query(default=None, max_length=16),
    resolved: bool | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.SMARTBOARD_MANAGE])),
) -> list[BoardSecurityEventResponse]:
    stmt = scope_select(select(BoardSecurityEvent), BoardSecurityEvent)
    if board_id:
        stmt = stmt.where(BoardSecurityEvent.board_id == board_id)
    if risk_level:
        stmt = stmt.where(BoardSecurityEvent.risk_level == risk_level)
    if source:
        stmt = stmt.where(BoardSecurityEvent.source == source)
    if resolved is True:
        stmt = stmt.where(BoardSecurityEvent.resolved_at.is_not(None))
    elif resolved is False:
        stmt = stmt.where(BoardSecurityEvent.resolved_at.is_(None))
    stmt = stmt.order_by(BoardSecurityEvent.detected_at.desc()).limit(limit)
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(stmt)).scalars().all()
    return [BoardSecurityEventResponse.model_validate(row) for row in rows]


@router.patch("/api/v1/admin/security/board-events/{event_id}/resolve")
async def resolve_board_security_event(
    event_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.SMARTBOARD_MANAGE])),
) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(BoardSecurityEvent), BoardSecurityEvent).where(
            BoardSecurityEvent.event_id == event_id
        )
        row = guard_fetch_or_none((await session.execute(stmt)).scalar_one_or_none())
        if row is None:
            raise HTTPException(status_code=404, detail="Security event not found")
        if row.resolved_at is None:
            row.resolved_at = utc_now()
            row.resolved_by = ctx.user_id
            await session.commit()
    return {"status": "success", "event_id": event_id}
