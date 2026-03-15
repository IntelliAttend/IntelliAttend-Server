"""
Device Repository - Handles device binding database operations
"""

import logging
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class DeviceRepository(BaseRepository):
    """Repository for device binding data access"""

    collection_name = "device_bindings"

    async def get_device_binding(self, student_id: str) -> dict[str, Any] | None:
        """
        Get device binding for a student

        Args:
            student_id: Student identifier

        Returns:
            Device binding data or None
        """
        return await self.get_by_id(student_id)

    async def verify_device_binding(self, student_id: str, device_fingerprint_hash: str) -> bool:
        """
        Verify if device fingerprint matches registered device

        Args:
            student_id: Student identifier
            device_fingerprint_hash: Hashed device fingerprint

        Returns:
            True if match, False otherwise
        """
        binding = await self.get_device_binding(student_id)

        if not binding:
            return False

        return binding.get("device_fingerprint_hash") == device_fingerprint_hash

    async def register_device(
        self,
        student_id: str,
        device_fingerprint_hash: str,
        device_info: dict[str, Any] | None = None,
    ) -> str:
        """
        Register new device binding

        Args:
            student_id: Student identifier
            device_fingerprint_hash: Hashed device fingerprint
            device_info: Optional device metadata

        Returns:
            Binding document ID
        """
        from app.core.firebase import SERVER_TIMESTAMP

        binding_data = {
            "device_fingerprint_hash": device_fingerprint_hash,
            "registered_at": SERVER_TIMESTAMP,
            "status": "active",
        }

        if device_info:
            binding_data["device_info"] = device_info

        return await self.create(binding_data, doc_id=student_id)

    async def update_device_binding(
        self, student_id: str, new_device_fingerprint_hash: str, approval_required: bool = True
    ) -> None:
        """
        Update device binding (for device changes)

        Args:
            student_id: Student identifier
            new_device_fingerprint_hash: New hashed fingerprint
            approval_required: Whether admin approval is needed
        """
        from app.core.firebase import SERVER_TIMESTAMP

        update_data = {
            "pending_device_hash": new_device_fingerprint_hash,
            "change_requested_at": SERVER_TIMESTAMP,
            "status": "pending_approval" if approval_required else "active",
        }

        if not approval_required:
            update_data["device_fingerprint_hash"] = new_device_fingerprint_hash

        await self.update(student_id, update_data)
