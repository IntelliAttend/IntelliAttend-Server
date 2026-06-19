"""
Registration Pipeline Service — orchestrates the 6-step registration flow.

Step 1 — Lookup student by roll number
Step 2 — Generate & send OTP to institutional email
Step 3 — Verify OTP
Step 4 — Create Firebase user + password
Step 5 — Register device
Step 6 — Activate account
"""

import logging
from datetime import datetime, timezone

from firebase_admin import auth as firebase_auth

from app.core.database import get_session_factory
from app.repositories.user_repository import UserRepository, StudentRepository
from app.repositories.device_repository import DeviceRepository
from app.repositories.otp_repository import OTPVerification
from app.models.user import User
from app.models.department import Device

logger = logging.getLogger(__name__)


class RegistrationPipelineError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


class RegistrationPipelineService:
    """Handles the 6-step institutional registration flow."""

    def __init__(self):
        self.user_repo = UserRepository()
        self.student_repo = StudentRepository()
        self.device_repo = DeviceRepository()
        self.otp_service = OTPVerification()
        self.session_factory = get_session_factory()

    # ── Step 1: Lookup ──────────────────────────────────────────────────

    async def lookup_student(self, roll_number: str) -> dict:
        """Find a pre-loaded student by roll number. Returns user + profile info."""
        student = await self.student_repo.get_student_by_roll_number(roll_number)
        if not student:
            raise RegistrationPipelineError(
                "STUDENT_NOT_FOUND",
                f"No student found with roll number {roll_number}",
            )

        async with self.session_factory() as session:
            user = await session.get(User, student.user_id)
            if not user:
                raise RegistrationPipelineError(
                    "USER_NOT_FOUND",
                    "Student record exists but user account is missing",
                )

            if user.auth_status != "pending":
                raise RegistrationPipelineError(
                    "ALREADY_REGISTERED",
                    f"Student is already registered (status: {user.auth_status})",
                )

        return {
            "user_id": user.id,
            "name": user.name,
            "email": user.email,
            "roll_number": student.roll_number,
            "section_id": student.section_id,
        }

    # ── Step 2: Send OTP ────────────────────────────────────────────────

    async def send_otp(self, user_id: str) -> dict:
        """Generate OTP and send to the user's institutional email."""
        otp = await self.otp_service.generate_and_store(user_id)
        # TODO: integrate actual email sending (SMTP)
        logger.info("OTP for user %s: %s (would send email)", user_id, otp)
        return {"message": "OTP sent to your institutional email", "otp_debug": otp}

    # ── Step 3: Verify OTP ──────────────────────────────────────────────

    async def verify_otp(self, user_id: str, otp: str) -> dict:
        """Verify the OTP code. Updates auth_status to 'otp_verified' on success."""
        valid = await self.otp_service.verify(user_id, otp)
        if not valid:
            raise RegistrationPipelineError(
                "INVALID_OTP",
                "Invalid or expired OTP. Please request a new one.",
            )

        async with self.session_factory() as session:
            user = await session.get(User, user_id)
            if user:
                user.auth_status = "otp_verified"
                await session.commit()

        return {"message": "Email verified successfully"}

    # ── Step 4: Create Firebase User ────────────────────────────────────

    async def create_firebase_user(self, user_id: str, password: str) -> dict:
        """Create the Firebase Auth user and link firebase_uid to the local record."""
        async with self.session_factory() as session:
            user = await session.get(User, user_id)
            if not user:
                raise RegistrationPipelineError("USER_NOT_FOUND", "User not found")

            if user.firebase_uid:
                # Already has a Firebase account — this is a re-registration
                return {"firebase_uid": user.firebase_uid, "message": "Firebase account already exists"}

            try:
                firebase_user = firebase_auth.create_user(
                    email=user.email,
                    password=password,
                    display_name=user.name,
                )
                user.firebase_uid = firebase_user.uid
                await session.commit()

                logger.info(
                    "Created Firebase user for %s: firebase_uid=%s",
                    user.email, firebase_user.uid,
                )
                return {"firebase_uid": firebase_user.uid, "message": "Firebase account created"}

            except firebase_auth.EmailAlreadyExistsError:
                # User might already exist in Firebase but not linked locally
                logger.warning("Firebase email already exists for %s — fetching UID", user.email)
                firebase_user = firebase_auth.get_user_by_email(user.email)
                user.firebase_uid = firebase_user.uid
                await session.commit()
                return {"firebase_uid": firebase_user.uid, "message": "Linked existing Firebase account"}

    # ── Step 5: Register Device ──────────────────────────────────────────

    async def register_device(self, user_id: str, device_data: dict) -> dict:
        """Register a device for the user."""
        device_id = device_data.get("device_id") or device_data.get("deviceId", "")
        fingerprint = device_data.get("device_fingerprint") or device_data.get("fingerprint", "")

        if not device_id or not fingerprint:
            raise RegistrationPipelineError(
                "INVALID_DEVICE_DATA",
                "Device ID and fingerprint are required",
            )

        # Check if device already exists
        existing = await self.device_repo.get_by_user_and_device_id(user_id, device_id)
        if existing:
            return {"device_id": existing.id, "message": "Device already registered"}

        async with self.session_factory() as session:
            device = Device(
                user_id=user_id,
                device_fingerprint=fingerprint,
                device_info=device_data,
                platform=device_data.get("platform", "android"),
                is_trusted=True,
                is_rooted=device_data.get("is_rooted", False),
                status="active",
            )
            session.add(device)
            await session.commit()
            await session.refresh(device)

        return {"device_id": device.id, "message": "Device registered successfully"}

    # ── Step 6: Activate ────────────────────────────────────────────────

    async def activate_account(self, user_id: str) -> dict:
        """Final activation step — marks the account as active."""
        async with self.session_factory() as session:
            user = await session.get(User, user_id)
            if not user:
                raise RegistrationPipelineError("USER_NOT_FOUND", "User not found")

            user.auth_status = "active"
            user.first_login_completed = True
            await session.commit()

        logger.info("Account activated: user_id=%s", user_id)
        return {"message": "Account activated successfully"}
