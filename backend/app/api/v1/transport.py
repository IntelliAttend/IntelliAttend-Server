"""Transport API — /api/v1/transport/* (docs/PROTOCOL.md, milestone M1).

Three endpoints, deliberately: login (device JWT), tap (dedupe by
trip+card unique constraint), position (append-only, phone GPS is the
M1 source). Streaming/WS fan-out lands in M2 — Postgres is the truth.
"""

import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.transport import BusTapEvent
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
from app.services.transport_service import TransportService

router = APIRouter()
# Admin read surface. Mounted separately so device credentials never apply here.
admin_router = APIRouter(prefix="/api/v1/admin/transport", tags=["Transport: Admin"])
logger = logging.getLogger(__name__)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@admin_router.get("/tap-events")
async def admin_tap_events(
    limit: int = Query(100, ge=1, le=500),
    ctx: AuthContext = Depends(authorize()),
):
    """Recent bus tap history for the institution admin (module-gated)."""
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                scope_select(select(BusTapEvent), BusTapEvent)
                .order_by(BusTapEvent.received_at.desc())
                .limit(limit)
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "trip_id": r.trip_id,
                "device_id": r.device_id,
                "card_uid": r.card_uid,
                "direction": r.direction,
                "lat": r.lat,
                "lng": r.lng,
                "detected_at": r.detected_at_utc.isoformat() if r.detected_at_utc else None,
                "received_at": r.received_at.isoformat() if r.received_at else None,
            }
            for r in rows
        ]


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


# ── Phase 3: shared-service bus passenger assignments ─────────────────


@admin_router.get("/passengers")
async def admin_transport_passengers(
    bus_device_id: int | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    """Unified bus manifest: provider's bus with each student's true wing."""
    from app.core.tenancy.shared_services import list_shared_students
    from app.models.transport import TransportPassenger

    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_REQUIRED"})
    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(TransportPassenger), TransportPassenger).where(
            TransportPassenger.status == "active"
        )
        if bus_device_id is not None:
            stmt = stmt.where(TransportPassenger.bus_device_id == bus_device_id)
        rows = (await session.execute(stmt)).scalars().all()
    directory = {
        s["id"]: s
        for s in await list_shared_students(ctx.institution_id, "transport")
    }
    return [
        {
            "id": r.id,
            "bus_device_id": r.bus_device_id,
            "student_id": r.student_id,
            "student_institution_id": r.student_institution_id,
            "student_name": directory.get(r.student_id, {}).get("full_name"),
            "admission_no": directory.get(r.student_id, {}).get("admission_no"),
            "parent_contact": directory.get(r.student_id, {}).get("parent_contact"),
            "stop_name": r.stop_name,
            "pickup_point": r.pickup_point,
            "card_uid": r.card_uid,
        }
        for r in rows
    ]


@admin_router.post("/passengers", status_code=201)
async def admin_create_transport_passenger(
    body: dict,
    ctx: AuthContext = Depends(authorize()),
):
    from uuid import uuid4

    from app.core.tenancy.shared_services import resolve_shared_student
    from app.models.transport import BusDevice, TransportPassenger

    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_REQUIRED"})
    student_id = str(body.get("student_id") or "")
    bus_device_id = body.get("bus_device_id")
    if not student_id or bus_device_id is None:
        raise HTTPException(status_code=422, detail={"error_code": "FIELDS_REQUIRED"})
    projection = await resolve_shared_student(
        ctx.institution_id, "transport", student_id, body.get("student_institution_id")
    )
    factory = get_session_factory()
    async with factory() as session:
        device = (
            await session.execute(
                scope_select(select(BusDevice), BusDevice).where(BusDevice.id == int(bus_device_id))
            )
        ).scalar_one_or_none()
        if device is None:
            raise HTTPException(status_code=404, detail={"error_code": "BUS_DEVICE_NOT_FOUND"})
        row = TransportPassenger(
            id=f"tp_{uuid4().hex[:40]}",
            institution_id=ctx.institution_id,
            student_id=student_id,
            student_institution_id=str(projection["institution_id"]),
            bus_device_id=int(bus_device_id),
            stop_name=body.get("stop_name"),
            pickup_point=body.get("pickup_point"),
            card_uid=body.get("card_uid"),
            status="active",
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return {"id": row.id, "student_id": student_id,
                "student_institution_id": str(projection["institution_id"]),
                "bus_device_id": int(bus_device_id)}


@admin_router.delete("/passengers/{passenger_id}")
async def admin_deactivate_transport_passenger(
    passenger_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    from app.models.transport import TransportPassenger

    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(
                scope_select(select(TransportPassenger), TransportPassenger).where(
                    TransportPassenger.id == passenger_id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"error_code": "PASSENGER_NOT_FOUND"})
        row.status = "inactive"
        await session.commit()
        return {"status": "ok", "id": row.id}
