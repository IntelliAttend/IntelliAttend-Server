"""Transport service — bus device auth + tap/position recording (MVP M1).

Auth note: unlike SmartBoards (Firebase users), bus devices authenticate
with a pairing secret (docs/PROTOCOL.md device/login). Secrets are stored
as sha256 hashes; comparison is constant-time. Provisioning today is dev
auto-provision (TRANSPORT_AUTO_PROVISION env, permissive for bench);
fleet-tool provisioning arrives with the device-management milestone.

Direction truth: one BusBoarding row per (trip_id, card_uid) — first tap
inserts as IN ("boarded"), the next tap UPDATEs the row to OUT
("alighted"), repeats are idempotent "duplicate" (409-free: the device
may replay its queue and must be able to call blindly).
"""

import hashlib
import hmac
import logging
import os
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select

from app.core.database import bind_session_tenant, get_session_factory
from app.core.security import create_access_token, decode_token
from app.core.tenancy.context import get_required_tenant
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.time import ClientEpochOutOfBoundsError, validate_client_epoch
from app.models.transport import (
    BusBoarding,
    BusDevice,
    BusPosition,
    BusTapEvent,
    BusTrip,
)
from app.schemas.transport_schema import (
    DeviceLoginResponse,
    PositionRequest,
    TapEventOut,
    TapRequest,
    TapResponse,
    TrackPointOut,
)

logger = logging.getLogger(__name__)

AUTO_PROVISION = os.getenv("TRANSPORT_AUTO_PROVISION", "false").lower() == "true"
TOKEN_TTL_HOURS = 1
BEARER_PREFIX = "Bearer "

def _epoch_to_utc(seconds: int | None) -> datetime | None:
    """Device epoch -> aware UTC datetime. 0/None means unsynced -> NULL.

    Timestamp discipline (AGENTS rule 3 + migrations 0040/0041): never
    invent wall-clock times; a 0 from the device is stored as NULL and
    the server's received_at is the receipt truth. Bounds are enforced by
    :func:`app.core.time.validate_client_epoch` at the schema and service
    boundaries, so this conversion no longer accepts an unbounded epoch.
    """
    return validate_client_epoch(seconds)


def _bounded_device_time(seconds: int | None) -> datetime | None:
    """Apply the client-epoch bound at the service boundary too (defence in depth).

    Pydantic validates normal requests; this also protects direct callers and
    ``model_construct`` paths. The server's received_at stays authoritative.
    """
    try:
        return validate_client_epoch(seconds)
    except ClientEpochOutOfBoundsError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "CLIENT_EPOCH_OUT_OF_BOUNDS",
                "message": str(exc),
            },
        ) from exc

def _tap_event(
    device_id: int,
    trip_id: int,
    req: TapRequest,
    *,
    direction: str,
    detected: datetime | None,
    institution_id: str | None,
) -> BusTapEvent:
    """Geotagged tap-event row. lat/lng only when the phone supplied
    both — half a fix is worse than no fix on a map."""
    has_fix = req.lat is not None and req.lng is not None
    return BusTapEvent(
        institution_id=institution_id,
        trip_id=trip_id,
        device_id=device_id,
        card_uid=req.card_uid,
        direction=direction,
        lat=req.lat if has_fix else None,
        lng=req.lng if has_fix else None,
        detected_at_utc=detected,
    )

class TransportService:
    # ------------------------------------------------------------ auth
    @staticmethod
    def _hash(secret: str) -> str:
        return hashlib.sha256(secret.encode("utf-8")).hexdigest()

    @staticmethod
    async def device_login(device_uid: str, pairing_secret: str) -> DeviceLoginResponse:
        device_uid = device_uid.strip()
        secret_hash = TransportService._hash(pairing_secret)

        async with get_session_factory()() as session:
            result = await session.execute(
                scope_select(select(BusDevice), BusDevice).where(BusDevice.device_uid == device_uid).limit(1)
            )
            device = result.scalar_one_or_none()
            if device is None:
                if not AUTO_PROVISION:
                    raise HTTPException(status_code=401, detail="Unknown device")
                logger.info("Transport: auto-provisioning %s (dev flag)", device_uid)
                device = BusDevice(
                    device_uid=device_uid,
                    institution_id=get_required_tenant().tenant_id,
                    pairing_secret_hash=secret_hash,
                    label=f"auto-provisioned {device_uid}",
                )
                session.add(device)
                await session.commit()
                await session.refresh(device)
            elif not hmac.compare_digest(device.pairing_secret_hash, secret_hash):
                logger.warning("Transport: bad secret for %s", device_uid)
                raise HTTPException(status_code=401, detail="Bad pairing secret")
            elif device.status != "active":
                raise HTTPException(status_code=403, detail="Device disabled")

            # A bus device belongs to a campus; a suspended campus must not
            # be able to mint a fresh JWT for it.
            if device.institution_id:
                from app.core.tenancy.errors import TenantSuspendedError
                from app.core.tenancy.lifecycle_gate import assert_tenant_live

                try:
                    await assert_tenant_live(device.institution_id, session=session)
                except TenantSuspendedError as exc:
                    raise HTTPException(
                        status_code=403,
                        detail={"error_code": "TENANT_SUSPENDED", "message": str(exc)},
                    ) from exc

            if device.active_trip_id is None:
                trip = BusTrip(device_id=device.id, institution_id=device.institution_id)
                session.add(trip)
                await session.flush()
                device.active_trip_id = trip.id
                logger.info(
                    "Transport: auto-opened trip %s for %s (bench M1)",
                    trip.id,
                    device_uid,
                )
            device.last_seen_at = datetime.now(UTC)
            await session.commit()

        token = create_access_token(
            data={"sub": device_uid, "type": "bus_device"},
            expires_delta=timedelta(hours=TOKEN_TTL_HOURS),
        )
        return DeviceLoginResponse(
            access_token=token,
            token_type="bearer",
            expires_in=TOKEN_TTL_HOURS * 3600,
            device_uid=device_uid,
        )

    @staticmethod
    async def device_from_authorization(
        authorization: str | None,
    ) -> tuple[BusDevice, int]:
        """Bearer -> (device_row, device_db_id). Raises 401 on any mismatch."""

        if not authorization or not authorization.startswith(BEARER_PREFIX):
            raise HTTPException(status_code=401, detail="Missing bearer token")
        try:
            payload = decode_token(authorization[len(BEARER_PREFIX) :])
        except Exception as exc:  # invalid/expired JWT
            logger.debug("Transport auth decode failed: %s", exc)
            raise HTTPException(status_code=401, detail="Invalid token") from exc
        if payload.get("type") != "bus_device":
            raise HTTPException(status_code=403, detail="Not a bus device token")

        device_uid = str(payload.get("sub", ""))
        async with get_session_factory()() as session:
            result = await session.execute(
                scope_select(select(BusDevice), BusDevice).where(BusDevice.device_uid == device_uid).limit(1)
            )
            device = result.scalar_one_or_none()
            if device is not None and device.institution_id:
                from app.core.tenancy.errors import TenantSuspendedError
                from app.core.tenancy.lifecycle_gate import assert_tenant_live

                try:
                    await assert_tenant_live(device.institution_id, session=session)
                except TenantSuspendedError as exc:
                    raise HTTPException(
                        status_code=403,
                        detail={"error_code": "TENANT_SUSPENDED", "message": str(exc)},
                    ) from exc
        if device is None:
            raise HTTPException(status_code=401, detail="Unknown device")
        return device, device.id

    # ------------------------------------------------------------ taps
    @staticmethod
    async def record_tap(device: BusDevice, req: TapRequest) -> TapResponse:
        if device.status != "active":
            raise HTTPException(status_code=403, detail="Device disabled")

        detected = _bounded_device_time(req.detected_at_utc)
        async with get_session_factory()() as session:
            # Device requests have no user TenantContext; bind the session to
            # the authenticated bus device's tenant before any RFID lookup so
            # institution-scoped RLS policies apply to this transaction.
            await bind_session_tenant(session, device.institution_id)
            # RFID registry check (non-breaking): a registered card that is
            # suspended, lost or blacklisted cannot board. Legacy UIDs that are
            # not in the registry keep working until they are provisioned.
            try:
                from app.modules.rfid.registry import RfidRegistryService

                identity = await RfidRegistryService.lookup_any(session, req.card_uid)
            except Exception:
                identity = None
            if identity and identity.get("institution_id"):
                card_institution = str(identity["institution_id"])
                if card_institution != str(device.institution_id):
                    from app.core.tenancy.shared_services import is_authorized_shared_consumer

                    try:
                        authorized = await is_authorized_shared_consumer(
                            str(device.institution_id), card_institution, "transport"
                        )
                    except Exception:
                        authorized = False
                    if not authorized:
                        raise HTTPException(status_code=403, detail="CARD_WRONG_TENANT")
                if not identity.get("active"):
                    raise HTTPException(
                        status_code=403,
                        detail={
                            "error_code": "CARD_INACTIVE",
                            "message": f"Card is {identity.get('reason', 'inactive')}",
                        },
                    )

            trip_id = device.active_trip_id
            if trip_id:
                trip_ok = (
                    await session.execute(
                        scope_select(select(BusTrip.id), BusTrip)
                        .where(BusTrip.id == trip_id, BusTrip.status == "ACTIVE")
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if trip_ok is None:
                    trip_id = None
            if trip_id is None:
                # Bench M1 convenience: login/heartbeat opened the trip, but a
                # replays-only device may arrive without one. Keep the flow
                # self-healing instead of 409-friendly-failure.
                trip = BusTrip(device_id=device.id, institution_id=device.institution_id)
                session.add(trip)
                await session.flush()
                trip_id = trip.id
                async_session_device = guard_fetch_or_none(
                    await session.get(BusDevice, device.id)
                )
                if async_session_device is None:
                    raise HTTPException(
                        status_code=404, detail="DEVICE_NOT_FOUND"
                    )
                async_session_device.active_trip_id = trip_id

            existing = (
                await session.execute(
                    scope_select(select(BusBoarding), BusBoarding).where(
                        BusBoarding.trip_id == trip_id,
                        BusBoarding.card_uid == req.card_uid,
                    )
                )
            ).scalar_one_or_none()

            if existing is None:
                row = BusBoarding(
                    institution_id=device.institution_id,
                    trip_id=trip_id,
                    card_uid=req.card_uid,
                    direction="IN",
                    detected_at_utc=detected,
                    device_generated_at_ms=req.device_generated_at_ms,
                )
                session.add(row)
                session.add(
                    _tap_event(device.id, trip_id, req, direction="IN", detected=detected, institution_id=device.institution_id)
                )
                await session.commit()
                return TapResponse(
                    status="boarded",
                    card_uid=req.card_uid,
                    direction="IN",
                    trip_id=trip_id,
                    boarding_id=row.id,
                )

            if existing.direction == "IN":
                existing.direction = "OUT"
                existing.detected_at_utc = detected or existing.detected_at_utc
                existing.device_generated_at_ms = (
                    req.device_generated_at_ms or existing.device_generated_at_ms
                )
                session.add(
                    _tap_event(device.id, trip_id, req, direction="OUT", detected=detected, institution_id=device.institution_id)
                )
                await session.commit()
                return TapResponse(
                    status="alighted",
                    card_uid=req.card_uid,
                    direction="OUT",
                    trip_id=trip_id,
                    boarding_id=existing.id,
                )

            # Already OUT: replays (offline queue) land here — idempotent,
            # and deliberately NOT appended to the event log (a replayed
            # tap is the same physical event, not a new geotag).
            return TapResponse(
                status="duplicate",
                card_uid=req.card_uid,
                direction=existing.direction,
                trip_id=trip_id,
                boarding_id=existing.id,
            )

    # ------------------------------------------------------- map feeds
    @staticmethod
    async def tap_events(
        device: BusDevice, trip_id: int | None = None, limit: int = 200
    ) -> list[TapEventOut]:
        """Geotagged tap events, newest first — feeds the companion map
        (which entry/exit happened at which coordinates). Defaults to
        the device's active trip."""
        trip = trip_id or device.active_trip_id
        async with get_session_factory()() as session:
            stmt = scope_select(select(BusTapEvent), BusTapEvent).where(BusTapEvent.device_id == device.id)
            if trip:
                stmt = stmt.where(BusTapEvent.trip_id == trip)
            rows = (
                (
                    await session.execute(
                        stmt.order_by(BusTapEvent.received_at.desc()).limit(limit)
                    )
                )
                .scalars()
                .all()
            )
        return [
            TapEventOut(
                id=r.id,
                trip_id=r.trip_id,
                card_uid=r.card_uid,
                direction=r.direction,
                lat=r.lat,
                lng=r.lng,
                detected_at_utc=r.detected_at_utc,
                received_at=r.received_at,
            )
            for r in rows
        ]

    @staticmethod
    async def track(
        device: BusDevice, trip_id: int | None = None, limit: int = 500
    ) -> list[TrackPointOut]:
        """Phone-GPS route polyline points, oldest first."""
        trip = trip_id or device.active_trip_id
        async with get_session_factory()() as session:
            stmt = scope_select(select(BusPosition), BusPosition).where(BusPosition.device_id == device.id)
            if trip:
                stmt = stmt.where(BusPosition.trip_id == trip)
            rows = (
                (
                    await session.execute(
                        stmt.order_by(BusPosition.received_at.asc()).limit(limit)
                    )
                )
                .scalars()
                .all()
            )
        return [
            TrackPointOut(
                lat=r.lat,
                lng=r.lng,
                speed_kph=r.speed_kph,
                received_at=r.received_at,
            )
            for r in rows
        ]

    # -------------------------------------------------------- positions
    @staticmethod
    async def record_position(
        device: BusDevice, req: PositionRequest
    ) -> int | None:
        """Append-only position row; returns the trip it attached to."""
        async with get_session_factory()() as session:
            row = BusPosition(
                institution_id=device.institution_id,
                device_id=device.id,
                trip_id=device.active_trip_id,
                source="phone",
                lat=req.lat,
                lng=req.lng,
                speed_kph=req.speed_kph,
                hdop=req.hdop,
                sats=req.sats,
                recorded_at_utc=_bounded_device_time(req.recorded_at_utc),
            )
            session.add(row)
            await session.commit()
            return row.trip_id
