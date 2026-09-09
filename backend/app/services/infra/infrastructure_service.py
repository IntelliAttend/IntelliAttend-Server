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
        if not submission.gps_latitudes or not submission.gps_longitudes:
            return {"suggested_gps": {"latitude": 0.0, "longitude": 0.0}}

        n = min(len(submission.gps_latitudes), len(submission.gps_longitudes))
        avg_lat = sum(submission.gps_latitudes[:n]) / n
        avg_lon = sum(submission.gps_longitudes[:n]) / n

        return {
            "suggested_gps": {"latitude": avg_lat, "longitude": avg_lon},
        }
