import hashlib
import logging
from datetime import datetime
from typing import Any, Optional

import firebase_admin
from firebase_admin import firestore

from app.schemas.smartboard_schema import SmartBoardHardwareInfo

logger = logging.getLogger(__name__)

# Lazy Firestore client — initialized on first use
_db: firestore.AsyncClient | None = None

def _get_firestore() -> firestore.AsyncClient:
    global _db
    if _db is None:
        _db = firestore.client()
    return _db

SERVER_TIMESTAMP = firestore.SERVER_TIMESTAMP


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
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def verify_device_binding(room_id: str, device_id: str) -> bool:
        """
        Security check: Ensures the requesting device is the AUTHORIZED hardware for this room.
        Used by ReactiveAttendanceService and Session Service.
        """
        from app.schemas.security_schema import SecurityEventCreate
        from app.services.security.security_alert_service import SecurityAlertService

        doc_ref = _get_firestore().collection(SmartBoardService.COLLECTION_NAME).document(device_id)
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
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def record_telemetry(device_id: str, telemetry_data: dict) -> bool:
        """
        Update hardware health metrics (CPU, RAM, Uptime) for the Admin Dashboard.
        """
        raise NotImplementedError("PostgreSQL migration pending")
