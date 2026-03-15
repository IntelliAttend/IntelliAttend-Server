"""
Unified Device Service - Static-method pattern with Firestore integration
Standardized for production usage across all portals.
"""

import hashlib
import logging
import os

logger = logging.getLogger(__name__)

from app.repositories.user_repository import StudentRepository

logger = logging.getLogger(__name__)

class DeviceService:
    """
    Enhanced device binding service using repositories
    """

    def __init__(self, student_repo: StudentRepository = None):
        self.student_repo = student_repo or StudentRepository()

    @staticmethod
    def _generate_salt(student_id: str) -> str:
        """Generate student-specific salt for device fingerprint hashing"""
        system_salt = os.getenv("DEVICE_FINGERPRINT_SALT", "default_salt_change_in_production")
        return hashlib.sha256(f"{student_id}:{system_salt}".encode()).hexdigest()

    @staticmethod
    def _hash_device_fingerprint(device_fingerprint: str, student_id: str) -> str:
        """Hash device fingerprint with student-specific salt"""
        salt = DeviceService._generate_salt(student_id)
        combined = f"{device_fingerprint}:{salt}"
        return hashlib.sha256(combined.encode()).hexdigest()

    async def get_registered_device(self, student_id: str) -> str | None:
        """Retrieve the registered device fingerprint hash for a student"""
        student_data = await self.student_repo.get_by_id(student_id)
        if student_data:
            return student_data.get("registered_device_fingerprint")
        return None

    async def verify_device(self, student_id: str, device_fingerprint: str) -> bool:
        """Verify if the provided device fingerprint matches the registered one"""
        hashed_fingerprint = self._hash_device_fingerprint(device_fingerprint, student_id)
        registered_hash = await self.get_registered_device(student_id)

        if registered_hash == hashed_fingerprint:
            from app.core.firebase import SERVER_TIMESTAMP
            await self.student_repo.update(
                student_id, {"device_metadata.last_verified": SERVER_TIMESTAMP}
            )
            return True

        return False

    async def verify_student_device(self, student_id: str, device_fingerprint_hash: str) -> None:
        """
        Verify student device and raise exception if mismatch
        """
        from fastapi import HTTPException, status
        is_valid = await self.verify_device(student_id, device_fingerprint_hash)
        if not is_valid:
             raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "DEVICE_MISMATCH", "message": "Device does not match registered device"}
            )

    async def increment_rooted_warning(self, student_id: str):
        """Increment rooted device warning counter"""
        from google.cloud.firestore import Increment
        await self.student_repo.update(student_id, {"rooted_device_warnings": Increment(1)})

