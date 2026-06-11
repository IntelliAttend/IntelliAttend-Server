import logging
from datetime import datetime, timezone, timedelta

from fastapi import HTTPException, status
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from app.core.firebase import db
from app.core.security import create_access_token, decode_token
from app.schemas.device_schema import (
    DeviceLoginResponse,
    DeviceHeartbeatRequest,
    DeviceVerifyOTPRequest,
)
from app.services.monitoring.audit_service import AuditService
from app.services.auth.otp_service import OTPService

def _generate_custom_token(uid: str | None) -> str | None:
    if not uid:
        return None
    from firebase_admin import auth
    token = auth.create_custom_token(uid, developer_claims={"role": "smartboard"})
    if isinstance(token, bytes):
        token = token.decode("utf-8")
    return token

logger = logging.getLogger(__name__)

class AccountableDeviceService:
    """
    Service for the Accountable Device Architecture (SmartBoard).
    Handles Firebase-authenticated login, OTP verification, and hardware binding.

    Follows the standardized auth pattern:
    - SmartBoard authenticates with Firebase Auth (email + password) directly
    - Server verifies Firebase ID Token via get_current_board
    - No custom JWTs issued — the SmartBoard uses its Firebase Auth session
    """
    
    COLLECTION_NAME = "smart_boards"

    @staticmethod
    async def authenticate_board(board_data: dict) -> DeviceLoginResponse:
        """
        Step 1: Board is already authenticated via Firebase ID Token (get_current_board).
        Checks registration status and triggers OTP if not registered.
        """
        board_id = board_data.get("board_id") or board_data.get("id")
        is_registered = board_data.get("is_registered", False)
        
        otp_required = False
        if not is_registered:
            it_admin_email = board_data.get("it_admin_email")
            if not it_admin_email:
                from app.core.config import settings
                it_admin_email = settings.ADMIN_NOTIFICATION_EMAIL

            await OTPService.generate_otp(
                user_id=board_id,
                email=it_admin_email,
                purpose="board_registration"
            )
            otp_required = True
            logger.info(f"📩 OTP Sent to {it_admin_email} for board {board_id} registration.")

            await AuditService.log_action(
                actor_id=board_id,
                action_type="BOARD_LOGIN_SUCCESS_IGNITION",
                resource="INFRASTRUCTURE",
                resource_id=board_id,
                details={"otp_sent_to": it_admin_email}
            )

        return DeviceLoginResponse(
            is_registered=is_registered,
            otp_required=otp_required,
            smart_board_id=board_id,
            classroom_id=board_data.get("classroom_id"),
        )

    @staticmethod
    async def verify_registration_otp(verify_data: DeviceVerifyOTPRequest) -> dict:
        """
        Step 2: Verify the OTP sent to the IT Admin.
        Returns a verification_token needed for the final binding.
        """
        board_id = verify_data.smart_board_id
        is_valid = await OTPService.verify_otp(
            user_id=board_id,
            otp=verify_data.otp,
            purpose="board_registration"
        )
        
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired OTP."
            )
            
        # Generate a temporary verification token (valid for 15 mins)
        verification_token = create_access_token(
            data={"sub": board_id, "type": "board_verification"},
            expires_delta=timedelta(minutes=15)
        )
        
        return {
            "status": "success",
            "verification_token": verification_token,
            "message": "OTP verified successfully."
        }

    @staticmethod
    async def complete_registration(board_id: str, hardware_id: str, verification_token: str, metadata: dict | None = None) -> dict:
        """
        Step 3: Finalize hardware binding using the verification token.
        Stores comprehensive hardware specs (brand, model, OS, storage, RAM, CPU, screen, etc.)
        in hardware_details field of the smart_boards document.
        """
        # 1. Validate Verification Token
        try:
            payload = decode_token(verification_token)
            if payload.get("type") != "board_verification" or payload.get("sub") != board_id:
                raise HTTPException(status_code=401, detail="Invalid verification token")
        except Exception:
            raise HTTPException(status_code=401, detail="Verification token expired or invalid")

        # 2. Check if account is provisioned
        alias_ref = db.collection(AccountableDeviceService.COLLECTION_NAME).document(board_id)
        alias_doc = await alias_ref.get()
        
        if not alias_doc.exists:
            raise HTTPException(status_code=404, detail="Provisioned account not found")
        
        board_data = alias_doc.to_dict()
        
        # 3. Prevent duplicate hardware binding
        hw_query = db.collection(AccountableDeviceService.COLLECTION_NAME).where(filter=FieldFilter("hardware_id", "==", hardware_id)).limit(1)
        hw_docs = [d async for d in hw_query.stream()]
        
        if hw_docs:
            existing_board = hw_docs[0].to_dict()
            if existing_board.get("board_id") != board_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"This hardware is already registered to another SmartBoard account ({existing_board.get('board_id')})."
                )

        # 4. Update Status
        update_payload = {
            "hardware_id": hardware_id,
            "fingerprint": hardware_id,
            "is_registered": True,
            "status": "ACTIVE",
            "registered_at": firestore.SERVER_TIMESTAMP,
            "last_seen_at": firestore.SERVER_TIMESTAMP,
            "setup_password_hash": None,
        }

        if metadata:
            update_payload["hardware_details"] = metadata
        
        # 5. Atomic Double-Write
        batch = db.batch()
        batch.set(alias_ref, update_payload, merge=True)

        # Primary record keyed by hardware_id for machine-to-machine speed
        primary_ref = db.collection(AccountableDeviceService.COLLECTION_NAME).document(hardware_id)
        batch.set(primary_ref, {**board_data, **update_payload}, merge=True)
        await batch.commit()

        # Cache hardware_id binding in Redis for heartbeat fast path
        from app.core import redis as redis_core

        redis_client = redis_core.redis_client
        if redis_client:
            try:
                await redis_client.setex(f"board:hw:{board_id}", 86400, hardware_id)
            except Exception as e:
                logger.debug("Failed to cache hardware_id for board %s: %s", board_id, e)
        
        # 6. Audit Log
        await AuditService.log_action(
            actor_id=board_id,
            action_type="BOARD_REGISTRATION_COMPLETED",
            resource="INFRASTRUCTURE",
            resource_id=board_id,
            details={"hardware_id": hardware_id, "method": "otp_verified", "specs_stored": bool(metadata)}
        )
        
        logger.info(f"✅ Board {board_id} successfully bound to hardware {hardware_id[:8]}... (hardware_details: {bool(metadata)})")
        
        # Generate a FRESH custom token — never cache/stored/reuse.
        # Custom tokens have a 1-hour TTL and are designed to be use-once,
        # generated-on-demand. A stale cached token will fail
        # signInWithCustomToken() on the client.
        firebase_uid = board_data.get("firebase_uid")
        fresh_custom_token = _generate_custom_token(firebase_uid)

        return {
            "board_id": board_id,
            "smart_board_id": board_id,
            "hardware_id": hardware_id,
            "status": "ACTIVE",
            "is_registered": True,
            "firebase_uid": firebase_uid,
            "custom_token": fresh_custom_token,
            "classroom_id": board_data.get("classroom_id"),
            "room_name": board_data.get("room_name"),
            "building": board_data.get("building"),
            "department": board_data.get("department"),
            "capacity": board_data.get("capacity", 60)
        }

    @staticmethod
    async def record_heartbeat(board_id: str, heartbeat: DeviceHeartbeatRequest) -> dict:
        """
        Periodic telemetry and health report.
        Uses canonical board_id (IASB-4208) as the single document key.

        Redis fast path: hardware_id binding is cached in Redis at registration
        time (key: board:hw:{board_id}), so the heartbeat avoids a Firestore
        read on every call. Falls through to Firestore on cache miss.
        """
        from app.core import redis as redis_core

        cache_key = f"board:hw:{board_id}"
        redis_client = redis_core.redis_client

        # Fast path: check Redis cache for hardware_id binding
        hardware_id_expected = None
        board_data = None
        if redis_client:
            try:
                hardware_id_expected = await redis_client.get(cache_key)
            except Exception as e:
                logger.debug("Heartbeat Redis cache miss for %s: %s", board_id, e)

        if hardware_id_expected:
            # Validate against cached binding
            if hardware_id_expected != heartbeat.hardware_id:
                raise HTTPException(status_code=401, detail="Hardware security binding violation.")
            # Write telemetry directly — no need to read the full doc
            doc_ref = db.collection(AccountableDeviceService.COLLECTION_NAME).document(board_id)
            telemetry_update = {
                "telemetry": {
                    "screen_state": heartbeat.screen_state,
                    "uptime_seconds": heartbeat.uptime_seconds,
                    "app_version": heartbeat.app_version,
                    "metrics": heartbeat.system_metrics.model_dump(),
                    "reported_at": heartbeat.timestamp
                },
                "last_seen_at": firestore.SERVER_TIMESTAMP
            }
            await doc_ref.update(telemetry_update)
            return {"status": "ok", "server_time": datetime.now(timezone.utc)}

        # Slow path: cache miss — read from Firestore and re-validate
        doc_ref = db.collection(AccountableDeviceService.COLLECTION_NAME).document(board_id)
        doc = await doc_ref.get()
        if not doc.exists:
            raise HTTPException(status_code=404, detail="Board not found")
        board_data = doc.to_dict()

        if board_data.get("hardware_id") != heartbeat.hardware_id or board_data.get("board_id") != board_id:
            raise HTTPException(status_code=401, detail="Hardware security binding violation.")

        telemetry_update = {
            "telemetry": {
                "screen_state": heartbeat.screen_state,
                "uptime_seconds": heartbeat.uptime_seconds,
                "app_version": heartbeat.app_version,
                "metrics": heartbeat.system_metrics.model_dump(),
                "reported_at": heartbeat.timestamp
            },
            "last_seen_at": firestore.SERVER_TIMESTAMP
        }

        await doc_ref.update(telemetry_update)

        # Populate Redis cache for next heartbeat
        if redis_client and board_data and board_data.get("hardware_id"):
            try:
                await redis_client.setex(cache_key, 86400, board_data["hardware_id"])
            except Exception as e:
                logger.debug("Failed to cache hardware_id for %s: %s", board_id, e)

        return {"status": "ok", "server_time": datetime.now(timezone.utc)}
