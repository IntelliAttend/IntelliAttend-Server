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

from app.core.database import get_session_factory
from app.core.security import create_access_token, decode_token
from app.models.transport import BusBoarding, BusDevice, BusPosition, BusTrip
from app.schemas.transport_schema import (
    DeviceLoginResponse,
    PositionRequest,
    TapRequest,
    TapResponse,
)

logger = logging.getLogger(__name__)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
AUTO_PROVISION = os.getenv("TRANSPORT_AUTO_PROVISION", "true").lower() == "true"
TOKEN_TTL_HOURS = 1
BEARER_PREFIX = "Bearer "


def _epoch_to_utc(seconds: int | None) -> datetime | None:
    """Device epoch -> aware UTC datetime. 0/None means unsynced -> NULL.

    Timestamp discipline (AGENTS rule 3 + migrations 0040/0041): never
    invent wall-clock times; a 0 from the device is stored as NULL and
    the server's received_at is the receipt truth.
    """
    if not seconds or seconds <= 0:
        return None
    try:
        return EPOCH + timedelta(seconds=seconds)
    except OverflowError:
        return None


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
                select(BusDevice).where(BusDevice.device_uid == device_uid).limit(1)
            )
            device = result.scalar_one_or_none()
            if device is None:
                if not AUTO_PROVISION:
                    raise HTTPException(status_code=401, detail="Unknown device")
                logger.info("Transport: auto-provisioning %s (dev flag)", device_uid)
                device = BusDevice(
                    device_uid=device_uid,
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

            if device.active_trip_id is None:
                trip = BusTrip(device_id=device.id)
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
            trip_id = device.active_trip_id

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
                select(BusDevice).where(BusDevice.device_uid == device_uid).limit(1)
            )
            device = result.scalar_one_or_none()
        if device is None:
            raise HTTPException(status_code=401, detail="Unknown device")
        return device, device.id

    # ------------------------------------------------------------ taps
    @staticmethod
    async def record_tap(device: BusDevice, req: TapRequest) -> TapResponse:
        if device.status != "active":
            raise HTTPException(status_code=403, detail="Device disabled")

        detected = _epoch_to_utc(req.detected_at_utc)
        async with get_session_factory()() as session:
            trip_id = device.active_trip_id
            if trip_id:
                trip_ok = (
                    await session.execute(
                        select(BusTrip.id)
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
                trip = BusTrip(device_id=device.id)
                session.add(trip)
                await session.flush()
                trip_id = trip.id
                async_session_device = await session.get(BusDevice, device.id)
                async_session_device.active_trip_id = trip_id

            existing = (
                await session.execute(
                    select(BusBoarding).where(
                        BusBoarding.trip_id == trip_id,
                        BusBoarding.card_uid == req.card_uid,
                    )
                )
            ).scalar_one_or_none()

            if existing is None:
                row = BusBoarding(
                    trip_id=trip_id,
                    card_uid=req.card_uid,
                    direction="IN",
                    detected_at_utc=detected,
                    device_generated_at_ms=req.device_generated_at_ms,
                )
                session.add(row)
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
                await session.commit()
                return TapResponse(
                    status="alighted",
                    card_uid=req.card_uid,
                    direction="OUT",
                    trip_id=trip_id,
                    boarding_id=existing.id,
                )

            # Already OUT: replays (offline queue) land here — idempotent.
            return TapResponse(
                status="duplicate",
                card_uid=req.card_uid,
                direction=existing.direction,
                trip_id=trip_id,
                boarding_id=existing.id,
            )

    # -------------------------------------------------------- positions
    @staticmethod
    async def record_position(
        device: BusDevice, req: PositionRequest
    ) -> int | None:
        """Append-only position row; returns the trip it attached to."""
        async with get_session_factory()() as session:
            row = BusPosition(
                device_id=device.id,
                trip_id=device.active_trip_id,
                source="phone",
                lat=req.lat,
                lng=req.lng,
                speed_kph=req.speed_kph,
                hdop=req.hdop,
                sats=req.sats,
                recorded_at_utc=_epoch_to_utc(req.recorded_at_utc),
            )
            session.add(row)
            await session.commit()
            return row.trip_id
