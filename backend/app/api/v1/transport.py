"""Transport API — /api/v1/transport/* (docs/PROTOCOL.md, milestone M1).

Three endpoints, deliberately: login (device JWT), tap (dedupe by
trip+card unique constraint), position (append-only, phone GPS is the
M1 source). Streaming/WS fan-out lands in M2 — Postgres is the truth.
"""

import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header

from app.services.transport_service import TransportService
from app.schemas.transport_schema import (
    DeviceLoginRequest,
    DeviceLoginResponse,
    PositionAccepted,
    PositionRequest,
    TapEventOut,
    TapRequest,
    TapResponse,
    TrackPointOut,
)

router = APIRouter()
logger = logging.getLogger(__name__)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@router.post("/device/login", response_model=DeviceLoginResponse)
async def device_login(payload: DeviceLoginRequest) -> DeviceLoginResponse:
    """Pairing-secret login. Mirrors SmartBoard ignition in spirit:
    idempotent, returns a short-lived device JWT, throttling/audit later."""
    return await TransportService.device_login(
        payload.device_uid, payload.pairing_secret
    )


async def current_bus_device(
    authorization: str | None = Header(default=None),
):
    """Shared bearer dependency for tap + position."""
    device, _device_id = await TransportService.device_from_authorization(
        authorization
    )
    return device


@router.post("/device/tap", response_model=TapResponse)
async def device_tap(
    payload: TapRequest,
    device=Depends(current_bus_device),
) -> TapResponse:
    """UID-only tap. Duplicate-safe by (trip_id, card_uid)UniqueConstraint:
    boarded -> alighted -> duplicate, replays are idempotent."""
    return await TransportService.record_tap(device, payload)


@router.post("/device/position", response_model=PositionAccepted)
async def device_position(
    payload: PositionRequest,
    device=Depends(current_bus_device),
) -> PositionAccepted:
    """Phone-GPS position stream (BLE-triggered on the phone side).
    Append-only; 200 with echo — position rows are never updated."""
    trip_id = await TransportService.record_position(device, payload)
    device_time = (
        EPOCH + timedelta(seconds=payload.recorded_at_utc)
        if payload.recorded_at_utc and payload.recorded_at_utc > 0
        else None
    )
    return PositionAccepted(
        trip_id=trip_id or 0,
        recorded_at_utc=device_time,
    )


@router.get("/device/tap-events", response_model=list[TapEventOut])
async def device_tap_events(
    trip_id: int | None = None,
    limit: int = 200,
    device=Depends(current_bus_device),
) -> list[TapEventOut]:
    """Geotagged tap history for the companion map (newest first).
    Defaults to the device's active trip; each event carries the
    phone-filled lat/lng at relay time."""
    return await TransportService.tap_events(
        device, trip_id=trip_id, limit=min(limit, 500)
    )


@router.get("/device/track", response_model=list[TrackPointOut])
async def device_track(
    trip_id: int | None = None,
    limit: int = 500,
    device=Depends(current_bus_device),
) -> list[TrackPointOut]:
    """Phone-GPS route polyline for the companion map (oldest first)."""
    return await TransportService.track(
        device, trip_id=trip_id, limit=min(limit, 2000)
    )
