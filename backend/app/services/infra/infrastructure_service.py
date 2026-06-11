import logging
from typing import Any

from app.core.firebase import db
from app.schemas.infrastructure_schema import FingerprintSubmission, RoomCreate
from app.services.monitoring.audit_service import AuditService

logger = logging.getLogger(__name__)


class InfrastructureService:
    """
    Handles physical room provisioning and trust mapping.
    Strictly for Super Admins in INFRA mode.
    """

    COLLECTION_ROOMS = "rooms"

    @staticmethod
    async def provision_room(tenant_id: str, room_data: RoomCreate, actor_id: str) -> str:
        """
        Create or Update a physically mapped room.
        """
        room_id = f"{tenant_id}_{room_data.block_id}_{room_data.room_number}".lower().replace(
            " ", "_"
        )

        doc_ref = db.collection(InfrastructureService.COLLECTION_ROOMS).document(room_id)

        # Check if locked
        snapshot = await doc_ref.get()
        if snapshot.exists and snapshot.get("is_locked"):
            raise ValueError("Room is LOCKED. Cannot modify trusted attributes without unlocking.")

        from app.core.firebase import SERVER_TIMESTAMP

        data = room_data.dict()
        data.update(
            {
                "room_id": room_id,
                "tenant_id": tenant_id,
                "is_locked": True,  # Auto-lock on creation for safety
                "created_at": SERVER_TIMESTAMP,
                "last_calibrated_at": SERVER_TIMESTAMP,
                "provisioned_by": actor_id,
            }
        )

        await doc_ref.set(data)

        await AuditService.log_action(
            actor_id=actor_id,
            action_type="ROOM_PROVISION",
            resource="INFRASTRUCTURE",
            resource_id=room_id,
            details={
                "lat": room_data.latitude,
                "lon": room_data.longitude,
            },
        )

        logger.info(f"Room provisioned and locked: {room_id}")
        return room_id

    @staticmethod
    async def calibrate_from_fingerprint(submission: FingerprintSubmission) -> dict[str, Any]:
        """
        Helper to average out raw scans into trusted anchors.
        Used by the provisioning app to 'Suggestion' mode.
        """
        # 1. Average GPS
        avg_lat = sum(p.latitude for p in submission.gps_readings) / len(submission.gps_readings)
        avg_lon = sum(p.longitude for p in submission.gps_readings) / len(submission.gps_readings)

        return {
            "suggested_gps": {"latitude": avg_lat, "longitude": avg_lon},
        }
