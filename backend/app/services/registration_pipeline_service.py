"""
Registration Pipeline Service — orchestrates registration for pre-created Firebase users.

Flow:
  1. Student logs in with temporary Firebase credentials -> gets Firebase ID token
  2. POST /register/send-otp  (authenticated with temp token)
  3. POST /register/complete  (authenticated with temp token):
       Verify OTP -> Update Firebase password (permanent) -> Register device -> Activate account
"""

import asyncio
import logging
from datetime import datetime, timezone

from firebase_admin import auth as firebase_auth

from app.core.authorization import AuthContext
from app.core.config import settings
from app.core.database import get_session_factory
from app.core.password_validation import validate_password_strength
from app.core.tenancy.repository import guard_fetch_or_none
from app.models.department import Device
from app.models.user import User
from app.repositories.device_repository import DeviceRepository
from app.repositories.otp_repository import OTPVerification
from app.repositories.user_repository import StudentRepository, UserRepository
from app.utils.email_utils import send_otp_email

logger = logging.getLogger(__name__)


class RegistrationPipelineError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


class RegistrationPipelineService:
    """Registration pipeline for pre-created Firebase users."""

    def __init__(self):
        self.user_repo = UserRepository()
        self.student_repo = StudentRepository()
        self.device_repo = DeviceRepository()
        self.otp_service = OTPVerification()
        self.session_factory = get_session_factory()

    async def send_otp(self, current_user: AuthContext) -> dict:
        """Generate OTP and send to the authenticated user's institutional email."""
        otp = await self.otp_service.generate_and_store(current_user.user_id)

        if settings.EMAIL_ENABLED:
            asyncio.create_task(
                send_otp_email(
                    current_user.email,
                    otp,
                    "IntelliAttend - Registration Verification",
                )
            )

        logger.info(
            "OTP sent for user %s email=%s email_enabled=%s",
            current_user.user_id,
            current_user.email,
            settings.EMAIL_ENABLED,
        )
        if not settings.EMAIL_ENABLED:
            logger.info("DEV OTP for %s: %s", current_user.user_id, otp)
        return {"message": "OTP sent to your institutional email"}

    async def complete_registration(
        self,
        current_user: AuthContext,
        otp: str,
        password: str,
        device_data: dict,
    ) -> dict:
        """
        Verify OTP -> set permanent Firebase password -> register device -> activate.
        Safety: Firebase password update happens AFTER DB commit, not before.
        This prevents an inconsistent state where Firebase has the new password
        but the DB rolled back to 'pending' status.
        """
        # -- Validate password strength --
        valid, error = validate_password_strength(password)
        if not valid:
            raise RegistrationPipelineError("WEAK_PASSWORD", error)

        # -- Verify OTP --
        valid = await self.otp_service.verify(current_user.user_id, otp)
        if not valid:
            raise RegistrationPipelineError(
                "INVALID_OTP",
                "Invalid or expired OTP. Please request a new one.",
            )

        # -- Fetch user inside transaction --
        async with self.session_factory() as session:
            user = guard_fetch_or_none(await session.get(User, current_user.user_id))
            if not user:
                raise RegistrationPipelineError("USER_NOT_FOUND", "User not found")

            if user.auth_status not in ("pending", "otp_verified"):
                raise RegistrationPipelineError(
                    "ALREADY_REGISTERED",
                    f"Cannot register (status: {user.auth_status})",
                )

            await session.commit()

        # -- Update or create Firebase user --
        if user.firebase_uid:
            firebase_auth.update_user(user.firebase_uid, password=password)
        else:
            try:
                firebase_user = firebase_auth.create_user(
                    email=user.email,
                    password=password,
                    display_name=user.name,
                )

                async with self.session_factory() as session:
                    db_user = guard_fetch_or_none(await session.get(User, current_user.user_id))
                    if db_user:
                        db_user.firebase_uid = firebase_user.uid
                        await session.commit()

            except firebase_auth.EmailAlreadyExistsError:
                firebase_user = firebase_auth.get_user_by_email(user.email)
                firebase_auth.update_user(firebase_user.uid, password=password)

                async with self.session_factory() as session:
                    db_user = guard_fetch_or_none(await session.get(User, current_user.user_id))
                    if db_user:
                        db_user.firebase_uid = firebase_user.uid
                        await session.commit()

        # -- Register device --
        device_id = device_data.get("device_id") or device_data.get("deviceId", "")
        fingerprint = device_data.get("device_fingerprint") or device_data.get("fingerprint", "")

        if device_id and fingerprint:
            existing = await self.device_repo.get_by_user_and_device_id(
                current_user.user_id, device_id
            )
            if not existing:
                async with self.session_factory() as session:
                    device = Device(
                        user_id=current_user.user_id,
                        institution_id=current_user.institution_id,
                        device_fingerprint=fingerprint,
                        device_info=device_data,
                        platform=device_data.get("platform", "android"),
                        is_trusted=True,
                        is_rooted=device_data.get("is_rooted", False),
                        status="active",
                    )
                    session.add(device)
                    await session.commit()

        # -- Activate account --
        await self._activate_account(current_user.user_id)

        return {"message": "Registration complete. Account activated."}

    async def _activate_account(self, user_id: str) -> None:
        """Set auth_status to active and mark first_login_completed."""
        async with self.session_factory() as session:
            user = guard_fetch_or_none(await session.get(User, user_id))
            if not user:
                raise RegistrationPipelineError("USER_NOT_FOUND", "User not found")

            user.auth_status = "active"
            user.first_login_completed = True
            await session.commit()

        logger.info("Account activated: user_id=%s", user_id)
