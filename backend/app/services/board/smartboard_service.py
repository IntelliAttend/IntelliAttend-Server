import hashlib
import logging

from app.core.tenancy.repository import scope_select
from app.schemas.smartboard_schema import SmartBoardHardwareInfo

logger = logging.getLogger(__name__)


class SmartBoardService:
    """
    Service for managing SmartBoard hardware registration and security binding.
    Protects classroom sessions from unauthorized laptop/BYOD access.
    All operations use PostgreSQL via BoardProfile model.
    """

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
        Uses PostgreSQL BoardProfile model.
        """
        from sqlalchemy import select

        from app.core.database import get_session
        from app.models.board_profile import BoardProfile

        async for session in get_session():
            stmt = scope_select(select(BoardProfile), BoardProfile).where(
                BoardProfile.user_id == device_id,
                BoardProfile.room_id == room_id,
                BoardProfile.status == "active",
                BoardProfile.deleted_at.is_(None),
            )
            result = await session.execute(stmt)
            board = result.scalar_one_or_none()
            break

        if not board:
            logger.error(
                "Unregistered Hardware Access: Device %s tried to access Room %s",
                device_id,
                room_id,
            )
            return False

        logger.info("Device %s verified for room %s", device_id, room_id)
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
