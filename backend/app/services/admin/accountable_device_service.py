import logging
from datetime import timedelta

from fastapi import HTTPException, status
from sqlalchemy import select

from app.core import time as time_mod
from app.core.database import get_session_factory
from app.core.security import create_access_token, decode_token
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.board_profile import BoardProfile
from app.models.user import User
from app.schemas.device_schema import (
    DeviceHeartbeatRequest,
    DeviceLoginResponse,
)
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)


class AccountableDeviceService:
    @staticmethod
    async def authenticate_board(board_data: dict) -> DeviceLoginResponse:
        board_id = board_data.get("board_id") or board_data.get("id")
        is_registered = False
        classroom_id = None
        has_hardware = False

        async with get_session_factory()() as session:
            user_stmt = scope_select(select(User), User, allow_no_campus=True).where(User.id == board_id).limit(1)
            user_result = await session.execute(user_stmt)
            user = user_result.scalar_one_or_none()
            if user and (
                user.auth_status == "disabled" or not user.is_active or user.deleted_at is not None
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "BOARD_DISABLED",
                        "message": "This SmartBoard has been disabled. Contact administration.",
                    },
                )

            stmt = scope_select(select(BoardProfile), BoardProfile, allow_no_campus=True).where(BoardProfile.user_id == board_id).limit(1)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()
            if bp and bp.status == "active":
                is_registered = True
                classroom_id = bp.room_id
                has_hardware = bool(bp.hardware_fingerprint)
            elif bp and bp.status in ("inactive", "deactivated"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "BOARD_DEACTIVATED",
                        "message": "This SmartBoard is deactivated. Contact administration.",
                    },
                )

        verification_token = None
        if not is_registered or not has_hardware:
            verification_token = create_access_token(
                data={
                    "sub": board_id,
                    "type": "board_verification",
                    "method": "login_token",
                },
                expires_delta=timedelta(minutes=15),
            )
            logger.info(
                "Board %s: registered=%s has_hardware=%s — verification token issued.",
                board_id,
                is_registered,
                has_hardware,
            )

            await AuditService.log_action(
                actor_id=board_id,
                action_type="BOARD_LOGIN_IGNITION",
                resource="INFRASTRUCTURE",
                resource_id=board_id,
                details={"registered": is_registered, "has_hardware": has_hardware},
            )

        return DeviceLoginResponse(
            is_registered=is_registered,
            smart_board_id=board_id,
            classroom_id=classroom_id,
            verification_token=verification_token,
            message=None,
        )

    @staticmethod
    async def complete_registration(
        board_id: str,
        hardware_id: str,
        verification_token: str,
        metadata: dict | None = None,
        firebase_uid: str | None = None,
    ) -> dict:
        board_id = board_id.strip().upper()
        if metadata:
            logger.info(
                "Device metadata received: brand=%s, model=%s, os=%s, cpu=%s",
                metadata.get("brand"),
                metadata.get("model"),
                metadata.get("os_name"),
                metadata.get("cpu_model"),
            )
            if not metadata.get("device_name"):
                logger.info("Full metadata keys: %s", list(metadata.keys()))
        else:
            logger.info("No metadata received from device")
        try:
            payload = decode_token(verification_token)
            if (
                payload.get("type") != "board_verification"
                or str(payload.get("sub", "")).upper() != board_id
            ):
                raise HTTPException(status_code=401, detail="Invalid verification token")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=401, detail="Verification token expired or invalid")

        async with get_session_factory()() as session:
            user_stmt = scope_select(select(User), User, allow_no_campus=True).where(User.id == board_id).limit(1)
            user_result = await session.execute(user_stmt)
            user = user_result.scalar_one_or_none()
            if not user:
                raise HTTPException(status_code=404, detail="Board user not found")
            # The verification token proves the board's identity, not that
            # its campus is still allowed to use the product.
            if getattr(user, "institution_id", None):
                from app.core.tenancy.errors import TenantSuspendedError
                from app.core.tenancy.lifecycle_gate import assert_tenant_live

                try:
                    await assert_tenant_live(user.institution_id, session=session)
                except TenantSuspendedError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "error_code": "TENANT_SUSPENDED",
                            "message": str(exc),
                        },
                    ) from exc
            if user.auth_status == "disabled" or not user.is_active or user.deleted_at is not None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Board disabled or deleted — cannot re-register.",
                )

            bp_stmt = scope_select(select(BoardProfile), BoardProfile, allow_no_campus=True).where(BoardProfile.user_id == board_id).limit(1)
            bp_result = await session.execute(bp_stmt)
            bp = bp_result.scalar_one_or_none()

            if bp and bp.status in ("inactive", "deactivated"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Board deactivated — cannot re-register. Contact administration.",
                )

            if bp:
                bp.hardware_fingerprint = hardware_id
                bp.status = "active"
                bp.device_name = (
                    metadata.get("device_name", f"SmartBoard-{board_id}")
                    if metadata
                    else f"SmartBoard-{board_id}"
                )
                if metadata:
                    bp.hardware_details = metadata
                bp.updated_at = time_mod.utc_now()
            else:
                bp = BoardProfile(
                    user_id=board_id,
                    hardware_fingerprint=hardware_id,
                    status="active",
                    device_name=metadata.get("device_name", f"SmartBoard-{board_id}")
                    if metadata
                    else f"SmartBoard-{board_id}",
                    hardware_details=metadata,
                    created_at=time_mod.utc_now(),
                    updated_at=time_mod.utc_now(),
                )
                session.add(bp)

            user.auth_status = "active"
            user.updated_at = time_mod.utc_now()

            if firebase_uid and not user.firebase_uid:
                user.firebase_uid = firebase_uid
                logger.info(
                    "Re-linked firebase_uid=%s for board %s during re-registration",
                    firebase_uid,
                    board_id,
                )

            if metadata:
                bp.os_name = metadata.get("os_name")
                bp.os_version = metadata.get("os_version")
                bp.firmware_version = metadata.get("firmware_version")
                bp.brand = metadata.get("brand")
                bp.model = metadata.get("model")
                bp.motherboard_serial = metadata.get("motherboard_serial")
                bp.disk_serial = metadata.get("disk_serial")
                bp.cpu_id = metadata.get("cpu_id")
                bp.cpu_model = metadata.get("cpu_model")
                bp.cpu_cores = metadata.get("cpu_cores")
                bp.cpu_arch = metadata.get("cpu_arch")
                bp.ram_gb = metadata.get("ram_gb")
                bp.ram_total_gb = metadata.get("ram_total_gb")
                bp.storage_type = metadata.get("storage_type")
                bp.storage_total_gb = metadata.get("storage_total_gb")
                bp.mac_address = metadata.get("mac_address")
                bp.network_wifi_mac = metadata.get("network_wifi_mac")
                bp.network_ip = metadata.get("network_ip")
                bp.screen_resolution = metadata.get("screen_resolution")
                bp.screen_size_inch = metadata.get("screen_size_inch")
                bp.touch_capable = metadata.get("touch_capable")

            room = None
            building = None
            department = None
            if bp.room_id:
                from app.models.department import Department, Room

                room = guard_fetch_or_none(await session.get(Room, bp.room_id))
                if room:
                    building = room.building
                    if room.department_id:
                        dept = guard_fetch_or_none(await session.get(Department, room.department_id))
                        department = dept.name if dept else None
            await session.commit()

        from app.core import redis as redis_core

        redis_client = redis_core.redis_client
        if redis_client:
            try:
                await redis_client.setex(f"board:hw:{board_id}", 86400, hardware_id)
            except Exception as e:
                logger.debug("Failed to cache hardware_id for board %s: %s", board_id, e)

        audit_method = payload.get("method") or "token"
        await AuditService.log_action(
            actor_id=board_id,
            action_type="BOARD_REGISTRATION_COMPLETED",
            resource="INFRASTRUCTURE",
            resource_id=board_id,
            details={"hardware_id": hardware_id, "method": audit_method},
        )

        firebase_uid = user.firebase_uid
        fresh_custom_token = None
        if firebase_uid:
            try:
                from firebase_admin import auth

                token = auth.create_custom_token(
                    firebase_uid, developer_claims={"role": "smartboard"}
                )
                if isinstance(token, bytes):
                    token = token.decode("utf-8")
                fresh_custom_token = token
            except Exception as e:
                logger.error("Failed to generate Firebase custom token: %s", e)

        return {
            "board_id": board_id,
            "smart_board_id": board_id,
            "hardware_id": hardware_id,
            "status": "ACTIVE",
            "is_registered": True,
            "classroom_id": room.id if room else (bp.room_id if bp else None),
            "room_id": room.id if room else (bp.room_id if bp else None),
            "room_name": room.room_number if room else None,
            "building": building,
            "department": department,
            "capacity": room.capacity if room else 60,
            "firebase_uid": firebase_uid,
            "custom_token": fresh_custom_token,
        }

    @staticmethod
    async def record_heartbeat(board_id: str, heartbeat: DeviceHeartbeatRequest) -> dict:
        from app.core import redis as redis_core

        cache_key = f"board:hw:{board_id}"
        redis_client = redis_core.redis_client

        hardware_id_expected = None
        if redis_client:
            try:
                hardware_id_expected = await redis_client.get(cache_key)
            except Exception as e:
                logger.debug("Heartbeat Redis cache miss for %s: %s", board_id, e)

        # Fast path: cache matches the presented hardware. Redis is advisory —
        # a stale/mismatched cache must never block a device whose DB binding is
        # valid, so ANY cache mismatch falls through to the authoritative DB path.
        if hardware_id_expected and hardware_id_expected == heartbeat.hardware_id:
            async with get_session_factory()() as session:
                stmt = scope_select(select(BoardProfile), BoardProfile, allow_no_campus=True).where(BoardProfile.user_id == board_id).limit(1)
                result = await session.execute(stmt)
                bp = result.scalar_one_or_none()
                if bp:
                    bp.last_heartbeat_at = time_mod.utc_now()
                    bp.last_telemetry_at = time_mod.utc_now()
                    bp.app_version = heartbeat.app_version
                    bp.screen_state = heartbeat.screen_state
                    if heartbeat.system_metrics:
                        bp.memory_usage_mb = heartbeat.system_metrics.memory_usage_mb
                        bp.cpu_load_percent = heartbeat.system_metrics.cpu_load_percent
                        bp.network_latency_ms = heartbeat.system_metrics.network_latency_ms
                    await session.commit()

            return {"status": "ok", "server_time": time_mod.utc_now()}

        async with get_session_factory()() as session:
            stmt = scope_select(select(BoardProfile), BoardProfile, allow_no_campus=True).where(BoardProfile.user_id == board_id).limit(1)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()
            if not bp:
                raise HTTPException(status_code=404, detail="Board not found")

            binding_valid = True
            if bp.hardware_fingerprint and bp.hardware_fingerprint != heartbeat.hardware_id:
                binding_valid = False
            if not binding_valid:
                raise HTTPException(status_code=401, detail="Hardware security binding violation.")

            bp.last_heartbeat_at = time_mod.utc_now()
            bp.last_telemetry_at = time_mod.utc_now()
            bp.app_version = heartbeat.app_version
            bp.screen_state = heartbeat.screen_state
            if heartbeat.system_metrics:
                bp.memory_usage_mb = heartbeat.system_metrics.memory_usage_mb
                bp.cpu_load_percent = heartbeat.system_metrics.cpu_load_percent
                bp.network_latency_ms = heartbeat.system_metrics.network_latency_ms
            await session.commit()

            if redis_client and bp.hardware_fingerprint:
                try:
                    await redis_client.setex(cache_key, 86400, bp.hardware_fingerprint)
                except Exception as e:
                    logger.debug("Failed to cache hardware_id for %s: %s", board_id, e)

        return {"status": "ok", "server_time": time_mod.utc_now()}
