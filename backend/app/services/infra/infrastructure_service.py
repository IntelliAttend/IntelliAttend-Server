import logging
from typing import Any

from app.schemas.infrastructure_schema import FingerprintSubmission, RoomCreate
from app.services.audit_service import AuditService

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
        raise NotImplementedError("PostgreSQL migration pending")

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
