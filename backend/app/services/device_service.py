"""
Unified Device Service - Static-method pattern with Firestore integration
Standardized for production usage across all portals.
"""

import hashlib
import logging
import os
from datetime import datetime

logger = logging.getLogger(__name__)

from app.repositories.user_repository import StudentRepository

logger = logging.getLogger(__name__)

class DeviceService:
    """
    Enhanced device binding service using repositories.
    Aligns with Mobile App SHA-256 fingerprinting ($fid|$androidId|$appInstanceKey).
    """

    def __init__(self, student_repo: StudentRepository = None):
        self.student_repo = student_repo or StudentRepository()

    async def get_registered_device(self, student_id: str) -> dict | None:
        """Retrieve the registered device details for a student"""
        student_data = await self.student_repo.get_by_id(student_id)
        if student_data:
            return {
                "fingerprint": student_data.get("device_fingerprint"),
                "device_id": student_data.get("device_id")
            }
        return None

    async def verify_device(self, student_id: str, device_fingerprint_hash: str) -> bool:
        """Verify if the provided device fingerprint hash matches the registered one"""
        # Mobile app sends SHA-256("$fid|$androidId|$appInstanceKey")
        registered_details = await self.get_registered_device(student_id)
        
        if not registered_details or not registered_details.get("fingerprint"):
            # If no fingerprint is bound, we bind it now (First-use Trust)
            # In production, this is typically handled during the /register/complete phase
            await self.student_repo.update(student_id, {"device_fingerprint": device_fingerprint_hash})
            logger.info("First-time device binding for student %s", student_id)
            return True

        if registered_details.get("fingerprint") == device_fingerprint_hash:
            from app.core.firebase import SERVER_TIMESTAMP
            await self.student_repo.update(
                student_id, {"device_last_verified": SERVER_TIMESTAMP}
            )
            return True

        return False

    async def verify_student_device(self, student_id: str, device_fingerprint_hash: str) -> None:
        """
        Verify student device and raise exception if mismatch.
        Flipping to LOCKED status if mismatch detected (Zero-Trust Enforcement).
        """
        from fastapi import HTTPException, status
        
        # Check if account is already locked
        student_data = await self.student_repo.get_by_id(student_id)
        if student_data and student_data.get("account_status") == "LOCKED":
             raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "ACCOUNT_LOCKED", "message": "Account is locked due to device mismatch. Please contact administrator or use Reset Protocol."}
            )

        is_valid = await self.verify_device(student_id, device_fingerprint_hash)
        
        if not is_valid:
            # Side Effect: Flip status to LOCKED
            await self.student_repo.update(student_id, {"account_status": "LOCKED"})
            logger.warning("SECURITY ALERT: Device mismatch for student %s. Account LOCKED.", student_id)
            
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "DEVICE_MISMATCH", "message": "Device does not match registered device. Your account has been locked for security."}
            )

    async def request_device_reset(self, student_id: str) -> str:
        """
        Initiate the Device Reset Protocol.
        1. Set status to PENDING_RESET.
        2. Generate a temporary reset token.
        3. (In production) Send email to student.
        """
        import secrets
        reset_token = secrets.token_urlsafe(32)
        
        await self.student_repo.update(student_id, {
            "account_status": "PENDING_RESET",
            "device_reset_token": reset_token,
            "pending_reset_flag": True
        })
        
        logger.info("Device reset requested for student %s. Status: PENDING_RESET.", student_id)
        return reset_token

    async def confirm_device_reset(self, student_id: str, reset_token: str) -> bool:
        """
        Finalize device reset.
        Clears the old fingerprint and returns to ACTIVE status for new binding.
        """
        student_data = await self.student_repo.get_by_id(student_id)
        if not student_data or student_data.get("device_reset_token") != reset_token:
            return False
            
        await self.student_repo.update(student_id, {
            "device_fingerprint": None,
            "device_id": None,
            "account_status": "ACTIVE",
            "device_reset_token": None,
            "pending_reset_flag": False,
            "last_reset_at": datetime.utcnow()
        })
        
        logger.info("Device reset confirmed for student %s. Ready for new binding.", student_id)
        return True

    async def increment_rooted_warning(self, student_id: str):
        """Increment rooted device warning counter"""
        from google.cloud.firestore import Increment
        await self.student_repo.update(student_id, {"rooted_device_warnings": Increment(1)})

