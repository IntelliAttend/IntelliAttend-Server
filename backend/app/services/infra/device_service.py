"""
Unified Device Service - Static-method pattern with PostgreSQL integration
Standardized for production usage across all portals.
"""

import logging
from datetime import UTC, datetime

logger = logging.getLogger(__name__)

from app.repositories.user_repository import StudentRepository

logger = logging.getLogger(__name__)


class DeviceService:
    """
    Enhanced device binding service using repositories.
    Aligns with Mobile App SHA-256 fingerprinting ($fid|$androidId|$appInstanceKey).
    """

    def __init__(self, student_repo: StudentRepository | None = None):
        self.student_repo = student_repo or StudentRepository()

    async def get_registered_device(self, student_id: str) -> dict | None:
        """Retrieve the registered device details for a student"""
        student_data = await self.student_repo.get_by_id(student_id)
        if student_data:
            return {
                "fingerprint": getattr(student_data, "device_fingerprint", None),
                "device_id": getattr(student_data, "device_id", None),
            }
        return None

    async def verify_device(self, student_id: str, device_fingerprint_hash: str) -> bool:
        """Verify if the provided device fingerprint hash matches the registered one"""
        raise NotImplementedError("PostgreSQL migration pending")

    async def verify_student_device(self, student_id: str, device_fingerprint_hash: str) -> None:
        """
        Verify student device and raise exception if mismatch.
        Flipping to LOCKED status if mismatch detected (Zero-Trust Enforcement).

        ════════════════════════════════════════════════════════════════════
        DEVICE BINDING CHECK — DISABLED
        ════════════════════════════════════════════════════════════════════
        Reason: Users with correct credentials were getting blocked with
        "account bound to another device" error, causing confusion.
        The 1:1 device binding policy is temporarily disabled to allow
        legitimate users to login from any device.

        To re-enable: Uncomment the block below and remove the pass statement.
        ════════════════════════════════════════════════════════════════════
        """
        pass  # Device binding check disabled — allow login with valid credentials

        # from fastapi import HTTPException, status

        # # Check if account is already locked
        # student_data = await self.student_repo.get_by_id(student_id)
        # if student_data and student_data.get("account_status") == "LOCKED":
        #     raise HTTPException(
        #         status_code=status.HTTP_403_FORBIDDEN,
        #         detail={
        #             "error_code": "ACCOUNT_LOCKED",
        #             "message": "Account is locked due to device mismatch. Please contact administrator or use Reset Protocol.",
        #         },
        #     )

        # is_valid = await self.verify_device(student_id, device_fingerprint_hash)

        # if not is_valid:
        #     # Side Effect: Flip status to LOCKED
        #     await self.student_repo.update(student_id, {"account_status": "LOCKED"})
        #     logger.warning(
        #         "SECURITY ALERT: Device mismatch for student %s. Account LOCKED.", student_id
        #     )

        #     raise HTTPException(
        #         status_code=status.HTTP_403_FORBIDDEN,
        #         detail={
        #             "error_code": "DEVICE_MISMATCH",
        #             "message": "Device does not match registered device. Your account has been locked for security.",
        #         },
        #     )

    async def request_device_reset(self, student_id: str) -> str:
        """
        Initiate the Device Reset Protocol (DEPRECATED - use request_device_reset_with_role).
        Kept for backward compatibility but logs a deprecation warning.

        1. Set status to PENDING_RESET.
        2. Generate a temporary reset token.
        3. (In production) Send email to student.
        """
        logger.warning(
            "DEPRECATION: request_device_reset called without role check for %s. "
            "Use request_device_reset_with_role instead.",
            student_id,
        )
        import secrets

        reset_token = secrets.token_urlsafe(32)

        await self.student_repo.update(
            student_id,
            {
                "account_status": "PENDING_RESET",
                "device_reset_token": reset_token,
                "pending_reset_flag": True,
            },
        )

        logger.info("Device reset requested for student %s. Status: PENDING_RESET.", student_id)
        return reset_token

    async def request_device_reset_with_role(
        self,
        target_user_id: str,
        target_user_role: str,
        actor_id: str,
        actor_role: str,
    ) -> dict:
        """
        Role-enforced Device Reset Protocol.

        Policy:
        - Student resets: Only admin or super_admin can initiate.
        - Faculty resets: Self-service allowed (actor_id == target_user_id).

        Args:
            target_user_id: The user whose device is being reset.
            target_user_role: Role of the target user ('student' or 'faculty').
            actor_id: ID of the person performing the reset.
            actor_role: Role of the person performing the reset.

        Returns:
            Dict with reset_token and status.

        Raises:
            HTTPException: 403 if the actor lacks permission.
        """
        import secrets

        from fastapi import HTTPException, status

        # POLICY: Student resets require admin/super_admin
        if target_user_role == "student":
            if actor_role not in ("admin", "super_admin"):
                logger.warning(
                    "SECURITY: Unauthorized device reset attempt. actor=%s (role=%s) tried to reset student=%s",
                    actor_id,
                    actor_role,
                    target_user_id,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "RESET_UNAUTHORIZED",
                        "message": "Student device resets require admin or super_admin privileges. "
                        "Please contact your department administrator.",
                    },
                )

        # POLICY: Faculty can self-service only
        elif target_user_role == "faculty":
            if actor_id != target_user_id and actor_role not in ("admin", "super_admin"):
                logger.warning(
                    "SECURITY: Unauthorized faculty reset attempt. actor=%s tried to reset faculty=%s",
                    actor_id,
                    target_user_id,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "RESET_UNAUTHORIZED",
                        "message": "Faculty resets can only be initiated by the faculty member themselves or an admin.",
                    },
                )

        # Generate reset token
        reset_token = secrets.token_urlsafe(32)

        await self.student_repo.update(
            target_user_id,
            {
                "account_status": "PENDING_RESET",
                "device_reset_token": reset_token,
                "pending_reset_flag": True,
                "reset_requested_by": actor_id,
                "reset_requested_role": actor_role,
                "reset_requested_at": datetime.now(UTC),
            },
        )

        logger.info(
            "Device reset authorized: target=%s (role=%s), actor=%s (role=%s)",
            target_user_id,
            target_user_role,
            actor_id,
            actor_role,
        )

        return {
            "reset_token": reset_token,
            "status": "PENDING_RESET",
            "target_user_id": target_user_id,
            "authorized_by": actor_id,
        }

    async def confirm_device_reset(self, student_id: str, reset_token: str) -> bool:
        """
        Finalize device reset.
        Clears the old fingerprint and returns to ACTIVE status for new binding.
        """
        student_data = await self.student_repo.get_by_id(student_id)
        if not student_data or getattr(student_data, "device_reset_token", None) != reset_token:
            return False

        await self.student_repo.update(
            student_id,
            {
                "device_fingerprint": None,
                "device_id": None,
                "account_status": "ACTIVE",
                "device_reset_token": None,
                "pending_reset_flag": False,
                "last_reset_at": datetime.now(UTC),
            },
        )

        logger.info("Device reset confirmed for student %s. Ready for new binding.", student_id)
        return True

    async def increment_rooted_warning(self, student_id: str):
        """Increment rooted device warning counter"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def approve_device_change(request_id: str, admin_id: str) -> bool:
        """
        Approve a device change request.
        Updates the request status and replaces the student's bound device fingerprint.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def reject_device_change(request_id: str, admin_id: str, rejection_reason: str) -> bool:
        """
        Reject a device change request.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_device_history(student_id: str) -> list[dict]:
        """
        Retrieve the device audit trail for a specific student.
        Returns a list of device change requests and resolutions.
        """
        raise NotImplementedError("PostgreSQL migration pending")
