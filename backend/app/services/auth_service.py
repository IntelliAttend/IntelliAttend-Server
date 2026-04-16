"""
Unified Auth Service - Static-method pattern with repository integration
Handles JWT generation, user verification, and Firebase integration.
"""

import hashlib
import logging
from datetime import datetime, timedelta

from fastapi import HTTPException, Request, status
from firebase_admin import auth

from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash_async,
    verify_password_async,
)
from app.repositories.user_repository import UserRepository
from app.schemas.auth_schema import FirebaseLoginRequest, LoginRequest, TokenResponse
from app.services.audit_service import AuditService
from app.services.otp_service import OTPService
from app.services.student_service import StudentService
from app.utils.email_utils import send_security_alert_email

logger = logging.getLogger(__name__)


class AuthService:
    """Handle authentication and token management with static methods"""

    @staticmethod
    async def authenticate_user(
        login_data: LoginRequest, role: str, request: Request = None
    ) -> TokenResponse:
        """Authenticate user and return JWT tokens"""
        user_repo = UserRepository()
        # v4.0: Strictly use Email ID for authentication and Document ID lookup
        normalized_email = login_data.email.strip().lower()
        user_data = await user_repo.get_by_id(normalized_email)

        # CRITICAL: Verify the role matches exactly what the endpoint expects
        if not user_data or user_data.get("role") != role:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid credentials for {role} role",
            )

        # Determine primary identity (Email)
        primary_identity = normalized_email

        # Capture metadata
        ip_address = request.client.host if request and request.client else "Unknown"
        user_agent = request.headers.get("User-Agent", "Unknown") if request else "Unknown"
        metadata = {"device": user_agent, "role": role}

        if "password_hash" in user_data and not await verify_password_async(
            login_data.password, user_data["password_hash"]
        ):
            await AuditService.log_action(
                actor_id=primary_identity,
                action_type="LOGIN_FAILED",
                resource="AUTH",
                resource_id=primary_identity,
                details={"reason": "Invalid password", **metadata},
                ip_address=ip_address,
            )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password")

        # Log success for admins
        if role in ["admin", "super_admin"]:
            await AuditService.log_action(
                actor_id=primary_identity,
                action_type="LOGIN_SUCCESS",
                resource="AUTH",
                resource_id=primary_identity,
                details=metadata,
                ip_address=ip_address,
            )

        token_data = {"sub": primary_identity, "role": role, "email": primary_identity}

        # Hardware binding
        if login_data.device_id:
            token_data["dhsh"] = hashlib.sha256(login_data.device_id.encode()).hexdigest()

        profile_data = user_data.copy()
        if "password_hash" in profile_data:
            del profile_data["password_hash"]

        if role == "student":
            student_info = await StudentService.get_full_profile(primary_identity)
            if student_info and "error" not in student_info:
                token_data["section_id"] = student_info.get("section_id")
                profile_data.update(student_info)

        return TokenResponse(
            access_token=create_access_token(token_data),
            refresh_token=create_refresh_token(token_data),
            token_type="bearer",
            expires_in=settings.JWT_EXPIRES_IN,
            user=profile_data,
        )

    @staticmethod
    async def authenticate_with_firebase(
        login_data: FirebaseLoginRequest, request: Request = None
    ) -> TokenResponse:
        """
        Authenticate using Firebase token (Google/Email) and enforce Device Binding.
        v4.0 Hardened Governance: Institutional Email only + 1-Device Sync.
        """
        user_repo = UserRepository()

        # Capture metadata
        ip_address = request.client.host if request and request.client else "Unknown"
        user_agent = request.headers.get("User-Agent", "Unknown") if request else "Unknown"
        metadata = {"device": user_agent, "role": login_data.role, "method": "firebase"}

        try:
            decoded_token = auth.verify_id_token(login_data.token)
        except Exception as e:
            raise HTTPException(status_code=401, detail=f"Invalid Firebase token: {str(e)}")

        uid = decoded_token.get("uid")
        email = decoded_token.get("email")

        # 1. Institutional Domain Enforcement
        if not email or not email.lower().endswith("@mrcet.ac.in"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "INVALID_DOMAIN",
                    "message": "Only @mrcet.ac.in accounts are permitted.",
                },
            )

        # 2. Identify User
        primary_id = email.lower()  # Default to email in v4.0
        if login_data.role == "student" and "@mrcet.ac.in" in email.lower():
            primary_id = email.split("@")[0].upper()  # Roll Number for students

        user_data = await user_repo.get_by_id(primary_id)

        if not user_data:
            # Check if they exist as a student profile first
            profile = await StudentService.get_full_profile(primary_id)

            if not profile or "error" in profile:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "USER_NOT_ONBOARDED",
                        "message": "No profile found. Please register first.",
                    },
                )

            # If profile exists but user document doesn't, they need to register.
            # In Google Auth flow, if they provide device_info, we could auto-onboard,
            # BUT the user wants the OTP flow for registration.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "REGISTRATION_REQUIRED",
                    "message": "Please complete your registration first.",
                },
            )

        # 3. HARDWARE BINDING GATE (v4.0 Cooldown Enforcement / v4.1 Last-Login-Wins)
        registered_fp = user_data.get("device_fingerprint")
        registered_did = user_data.get("device_id")

        if registered_fp and login_data.device_info:
            current_fp = login_data.device_info.device_fingerprint
            current_did = login_data.device_info.device_id

            if registered_fp != current_fp or registered_did != current_did:
                # Device Mismatch Detected — check whether admin has permitted a swap.
                permit_swap = user_data.get("permit_swap", False)

                if permit_swap:
                    # ----------------------------------------------------------------
                    # "Last-Login-Wins" path (v4.1)
                    # Admin pre-approved this swap. Accept the new device and kick the
                    # old session out immediately.
                    # ----------------------------------------------------------------
                    old_uid = user_data.get("firebase_uid")

                    # Step A: Revoke all tokens for the OLD device / session
                    if old_uid:
                        from app.services.token_blacklist_service import TokenBlacklistService

                        await TokenBlacklistService.revoke_all_user_tokens(
                            uid=old_uid,
                            ttl_seconds=settings.JWT_EXPIRES_IN,
                        )
                        logger.warning(
                            "Last-Login-Wins: Old session revoked for user %s (old_uid=%s)",
                            primary_id,
                            old_uid,
                        )

                    # Step B: Rewrite device binding in Firestore + consume the swap permit
                    new_device_data = {
                        "device_fingerprint": current_fp,
                        "device_id": current_did,
                        "device_brand": (
                            login_data.device_info.device_brand
                            if hasattr(login_data.device_info, "device_brand")
                            else None
                        ),
                        "device_model": (
                            login_data.device_info.device_model
                            if hasattr(login_data.device_info, "device_model")
                            else None
                        ),
                        "permit_swap": False,  # Consume the permit
                        "bypass_cooldown_until": None,  # Clear bypass window
                        "updated_at": datetime.utcnow(),
                    }
                    await user_repo.update_user(primary_id, new_device_data)

                    # Step C: Audit trail
                    await AuditService.log_action(
                        actor_id=primary_id,
                        action_type="PERMITTED_DEVICE_SWAP_KICK_OLD",
                        resource="AUTH",
                        resource_id=primary_id,
                        details={
                            "old_fp": registered_fp,
                            "new_fp": current_fp,
                            "old_uid": old_uid,
                            "method": "last_login_wins",
                            **metadata,
                        },
                        ip_address=ip_address,
                    )

                    # Reload user_data with updated binding for token generation below
                    user_data.update(new_device_data)
                    logger.info("Last-Login-Wins swap complete for user %s", primary_id)

                    # NOTE: clear_user_revocation is called AFTER we issue the new token
                    # (see further below, just before the return) so the new UID's token
                    # is not accidentally killed by the kill switch we just set above.

                else:
                    # ----------------------------------------------------------------
                    # Hard block — no admin permit, reject the new device
                    # ----------------------------------------------------------------
                    await AuditService.log_action(
                        actor_id=primary_id,
                        action_type="LOGIN_REJECTED_DEVICE_MISMATCH",
                        resource="AUTH",
                        resource_id=primary_id,
                        details={"registered": registered_fp, "attempted": current_fp, **metadata},
                        ip_address=ip_address,
                    )
                    import asyncio as _asyncio

                    _asyncio.create_task(
                        send_security_alert_email(
                            recipient_email=email,
                            event_type="UNAUTHORIZED_DEVICE_LOGIN_ATTEMPT",
                            user_id=primary_id,
                            device_info=login_data.device_info.model_dump(),
                        )
                    )
                    _asyncio.create_task(
                        send_security_alert_email(
                            recipient_email=settings.ADMIN_NOTIFICATION_EMAIL,
                            event_type="SECURITY_VIOLATION: DEVICE_MISMATCH",
                            user_id=primary_id,
                            device_info=login_data.device_info.model_dump(),
                            to_admin=True,
                        )
                    )

                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "error_code": "DEVICE_MISMATCH",
                            "message": "This account is bound to another device. Please contact administration for a manual reset.",
                            "registered_device": f"{user_data.get('device_brand', '')} {user_data.get('device_model', '')}",
                        },
                    )
        elif registered_fp and not login_data.device_info:
            # No device info provided for a registered account
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "DEVICE_INFO_REQUIRED",
                    "message": "Security policy requires device identification.",
                },
            )

        # 4. Success - Update Firebase UID if changed and Log
        update_payload = {"firebase_uid": uid, "last_login": datetime.utcnow()}
        await user_repo.update_user(primary_id, update_payload)

        await AuditService.log_action(
            actor_id=primary_id,
            action_type="LOGIN_SUCCESS",
            resource="AUTH",
            resource_id=primary_id,
            details=metadata,
            ip_address=ip_address,
        )

        # 5. Generate Tokens
        token_data = {"sub": primary_id, "role": login_data.role, "id": primary_id}
        profile_data = user_data.copy()
        if "password_hash" in profile_data:
            del profile_data["password_hash"]

        if login_data.role == "student":
            student_info = await StudentService.get_full_profile(primary_id)
            if student_info and "error" not in student_info:
                token_data["section_id"] = student_info.get("section_id")
                profile_data.update(student_info)

        # If we just performed a Last-Login-Wins device swap, clear the kill switch
        # that was set on the old UID so the NEW session (same uid) is not blocked.
        if user_data.get("permit_swap") is False and uid:
            # permit_swap was True and we set it to False above — this means a swap happened.
            # The old uid IS the current uid (Firebase UID doesn't change per login), so
            # we must clear the revocation key we just set to allow the new token through.
            from app.services.token_blacklist_service import TokenBlacklistService

            await TokenBlacklistService.clear_user_revocation(uid)

        return TokenResponse(
            access_token=create_access_token(token_data),
            refresh_token=create_refresh_token(token_data),
            token_type="bearer",
            expires_in=settings.JWT_EXPIRES_IN,
            user=profile_data,
        )

    @staticmethod
    def refresh_access_token(refresh_token: str) -> TokenResponse:
        """Refresh access token using a valid refresh token."""
        payload = decode_token(refresh_token)
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid refresh token")

        user_id = payload.get("sub")
        role = payload.get("role")

        token_data = {"sub": user_id, "role": role, "id": user_id}
        if payload.get("section_id"):
            token_data["section_id"] = payload.get("section_id")

        return TokenResponse(
            access_token=create_access_token(token_data),
            refresh_token=create_refresh_token(token_data),
            token_type="bearer",
            expires_in=settings.JWT_EXPIRES_IN,
        )

    @staticmethod
    async def initiate_password_reset(email: str) -> bool:
        """Initiate password reset using Email ONLY (v3.2)."""
        user_repo = UserRepository()
        from app.services.registration_service import RegistrationService

        normalized_id = await RegistrationService.resolve_identifier(email)

        # Verify user exists and get target email
        target_email = email.strip().lower()

        # Proceed with generation using target_email
        otp_service = OTPService()
        otp = await otp_service.generate_otp(
            normalized_id, purpose="password_reset", email=target_email
        )

        await AuditService.log_action(
            actor_id=normalized_id,  # Use normalized_id as actor_id for consistency with lookup
            action_type="PASSWORD_RESET_OTP_REQUESTED",
            resource="AUTH",
            resource_id=normalized_id,
            details={"email": target_email},
        )

        return True

    @staticmethod
    async def verify_password_reset_otp(user_id: str, otp: str) -> str | None:
        """Verify the 6-digit PIN and return a temporary reset token."""
        user_repo = UserRepository()
        # Normalize
        normalized_id = (
            user_id.strip().upper()
            if (user_id[0].isdigit() or user_id.upper().startswith("FAC"))
            else user_id.strip()
        )

        user_data = await user_repo.get_by_id(normalized_id)
        if not user_data:
            user_data = await user_repo.get_user_by_roll_number(normalized_id)

        if not user_data:
            return None

        primary_id = user_data.get("id")

        if await OTPService.verify_otp(primary_id, otp, purpose="password_reset"):
            await AuditService.log_action(
                actor_id=primary_id,
                action_type="OTP_VERIFICATION_SUCCESS",
                resource="AUTH",
                resource_id=primary_id,
                details={"purpose": "password_reset"},
            )
            return create_access_token(
                data={"sub": primary_id, "type": "password_reset_action"},
                expires_delta=timedelta(minutes=15),
            )

        await AuditService.log_action(
            actor_id=primary_id,
            action_type="OTP_VERIFICATION_FAILED",
            resource="AUTH",
            resource_id=primary_id,
            details={"purpose": "password_reset"},
        )
        return None

    @staticmethod
    async def complete_password_reset(reset_token: str, new_password: str) -> bool:
        """Complete password reset using the temporary reset token."""
        try:
            payload = decode_token(reset_token)
            if payload.get("type") != "password_reset_action":
                logger.error(f"RESET_FAILED: Invalid token type {payload.get('type')}")
                return False

            user_id = payload.get("sub")
            logger.info(f"RESET_DEBUG: Attempting update for user_id: {user_id}")
            user_repo = UserRepository()

            # Update password hash
            hashed_password = await get_password_hash_async(new_password)
            await user_repo.update_user(user_id, {"password_hash": hashed_password})

            logger.info(f"RESET_SUCCESS: Password updated for user {user_id}")
            await AuditService.log_action(
                actor_id=user_id,
                action_type="PASSWORD_RESET_COMPLETED",
                resource="AUTH",
                resource_id=user_id,
                details={},
            )
            return True
        except Exception as e:
            logger.error(f"RESET_COMPLETE_FAILED: {str(e)}", exc_info=True)
            await AuditService.log_action(
                actor_id="UNKNOWN",
                action_type="PASSWORD_RESET_COMPLETION_FAILED",
                resource="AUTH",
                resource_id="UNKNOWN",
                details={"error": str(e)},
            )
            return False
