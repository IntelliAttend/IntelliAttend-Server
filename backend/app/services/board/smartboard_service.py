import hashlib
import logging
from datetime import datetime
from typing import Any, Optional

from app.core.firebase import SERVER_TIMESTAMP, db
from app.schemas.smartboard_schema import SmartBoardHardwareInfo
from google.cloud.firestore_v1.base_query import FieldFilter

logger = logging.getLogger(__name__)


class SmartBoardService:
    """
    Service for managing SmartBoard hardware registration and security binding.
    Protects classroom sessions from unauthorized laptop/BYOD access.
    """

    COLLECTION_NAME = "smart_boards"

    @staticmethod
    def _generate_fingerprint(hardware: SmartBoardHardwareInfo) -> str:
        """
        Generates a unique hardware signature based on native Windows identifiers.
        """
        seed = f"{hardware.motherboard_serial}_{hardware.cpu_id}_{hardware.mac_address}"
        return hashlib.sha256(seed.encode()).hexdigest()

    @staticmethod
    async def register_smartboard(
        room_id: str, institution_id: str, hardware: SmartBoardHardwareInfo
    ) -> dict:
        """
        Onboard a new SmartBoard device.
        Step 1: Check if room already has a registered board.
        Step 2: Generate fingerprint and store hardware metadata.
        """
        device_id = SmartBoardService._generate_fingerprint(hardware)

        # 1. Check for existing board in this room
        existing_query = (
            db.collection(SmartBoardService.COLLECTION_NAME)
            .where(filter=FieldFilter("room_id", "==", room_id))
            .limit(1)
        )
        existing_docs = [doc async for doc in existing_query.stream()]

        if existing_docs:
            existing_data = existing_docs[0].to_dict()
            if existing_data["device_id"] != device_id:
                logger.warning(
                    "🚨 SmartBoard Replace Attempt: Room %s already has a different board registered.",
                    room_id,
                )
                # We store as PENDING for admin review
                status = "PENDING_REPLACEMENT"
            else:
                status = "ACTIVE"
        else:
            status = "ACTIVE"

        # 2. Store Registration
        registration_data = {
            "device_id": device_id,
            "room_id": room_id,
            "institution_id": institution_id,
            "hardware_details": hardware.model_dump(),
            "status": status,
            "registered_at": SERVER_TIMESTAMP,
            "last_seen_at": SERVER_TIMESTAMP,
        }

        await db.collection(SmartBoardService.COLLECTION_NAME).document(device_id).set(
            registration_data
        )
        logger.info(
            "📐 SmartBoard Registered: %s for Room %s (Status: %s)", device_id[:8], room_id, status
        )

        return {"device_id": device_id, "status": status, "room_id": room_id}

    @staticmethod
    async def verify_device_binding(room_id: str, device_id: str) -> bool:
        """
        Security check: Ensures the requesting device is the AUTHORIZED hardware for this room.
        Used by ReactiveAttendanceService and Session Service.
        """
        from app.schemas.security_schema import SecurityEventCreate
        from app.services.security.security_alert_service import SecurityAlertService

        doc_ref = db.collection(SmartBoardService.COLLECTION_NAME).document(device_id)
        doc = await doc_ref.get()

        if not doc.exists:
            logger.error(
                "🛑 Unregistered Hardware Access: Device %s tried to access Room %s",
                device_id,
                room_id,
            )

            # Security Audit: Potential Spoof attempt from a laptop/BYOD
            await SecurityAlertService.log_and_notify(
                SecurityEventCreate(
                    event_type="SMARTBOARD_SPOOF",
                    description=f"Unregistered hardware tried to access Room {room_id}.",
                    severity="HIGH",
                    metadata={"attempted_device_hash": device_id, "room_id": room_id},
                )
            )
            return False

        data = doc.to_dict()
        registered_room = data.get("room_id") or data.get("classroom_id")
        if registered_room != room_id:
            logger.warning(
                "🛑 Room Mismatch: Device %s is registered for %s but tried to access %s",
                device_id,
                data.get("room_id"),
                room_id,
            )

            # Security Audit: Hardware stolen or moved without authorization
            await SecurityAlertService.log_and_notify(
                SecurityEventCreate(
                    event_type="SMARTBOARD_SPOOF",
                    description=f"Hardware mismatch: Device registered for {data.get('room_id')} tried to access {room_id}.",
                    severity="HIGH",
                    metadata={
                        "device_id": device_id,
                        "registered_room": data.get("room_id"),
                        "attempted_room": room_id,
                    },
                )
            )
            return False

        if data.get("status") != "ACTIVE":
            logger.warning(
                "🛑 Board Disabled: Device %s status is %s", device_id, data.get("status")
            )
            return False

        # Update heartbeat
        await doc_ref.update({"last_seen_at": SERVER_TIMESTAMP})
        return True

    @staticmethod
    async def list_institutional_hardware(institution_id: str) -> list[dict]:
        """
        List all hardware assigned to a specific college/campus.
        """
        query = db.collection(SmartBoardService.COLLECTION_NAME).where(
            filter=FieldFilter("institution_id", "==", institution_id)
        )
        docs = query.stream()
        return [{"id": d.id, **d.to_dict()} async for d in docs]

    @staticmethod
    async def record_telemetry(device_id: str, telemetry_data: dict) -> bool:
        """
        Update hardware health metrics (CPU, RAM, Uptime) for the Admin Dashboard.
        """
        doc_ref = db.collection(SmartBoardService.COLLECTION_NAME).document(device_id)
        doc = await doc_ref.get()

        if not doc.exists:
            return False

        await doc_ref.update(
            {
                "telemetry": {**telemetry_data, "updated_at": SERVER_TIMESTAMP},
                "last_seen_at": SERVER_TIMESTAMP,
            }
        )
        return True
