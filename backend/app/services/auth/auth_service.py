"""
Unified Auth Service - Static-method pattern with repository integration
Handles JWT generation, user verification, and Firebase integration.
"""

import hashlib
import logging
from datetime import datetime, timedelta, timezone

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
from app.services.monitoring.audit_service import AuditService
from app.services.auth.otp_service import OTPService
from app.services.academic.student_service import StudentService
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
        normalized_email = login_data.email.strip().lower()
        user_data = await user_repo.get_by_id(normalized_email)

        if not user_data or user_data.get("role") != role:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid credentials for {role} role",
            )

        primary_identity = normalized_email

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

        if role in ["admin", "super_admin"]:
            await AuditService.log_action(
                actor_id=primary_identity,
                action_type="LOGIN_SUCCESS",
                resource="AUTH",
                resource_id=primary_identity,
                details=metadata,
                ip_address=ip_address,
            )

        uid = user_data.get("firebase_uid")
        if not uid:
            uid = await AuthService._ensure_firebase_uid(
                primary_identity, normalized_email, login_data.password, user_repo
            )

        token_data = {"sub": primary_identity, "role": role, "email": primary_identity}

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
    async def _ensure_firebase_uid(
        user_id: str, email: str, password: str, user_repo
    ) -> str:
        """
        Create a Firebase Auth account for users who registered via password/OTP
        but don't have a firebase_uid yet. This ensures the token revocation
        system (Redis kill switch) works for ALL users regardless of auth method.

        Uses anyio.to_thread.run_sync() because Firebase Admin SDK is synchronous.
        """
        import anyio
        from firebase_admin import auth as firebase_auth

        def _create_or_get_user():
            try:
                return firebase_auth.get_user_by_email(email), False
            except firebase_auth.UserNotFoundError:
                new_user = firebase_auth.create_user(
                    email=email,
                    email_verified=False,
                    password=password,
                    display_name=user_id,
                )
                return new_user, True

        try:
            fb_user, was_created = await anyio.to_thread.run_sync(_create_or_get_user)
            uid = fb_user.uid
            logger.info(
                "Firebase Auth account %s for %s (uid=%s)",
                "created" if was_created else "reused",
                user_id,
                uid,
            )
        except Exception as e:
            uid = hashlib.sha256(f"fallback:{user_id}".encode()).hexdigest()
            logger.warning(
                "Could not create Firebase Auth user for %s: %s. Using fallback uid %s",
                user_id, e, uid,
            )

        await user_repo.update_user(user_id, {"firebase_uid": uid})
        return uid

    @staticmethod
    async def login_or_auto_onboard(
        login_data: LoginRequest, request: Request = None
    ) -> dict:
        """
        Unified login for admin-created accounts.

        Returns a structured response that tells the client whether the user
        needs device registration or can go straight to the dashboard.

        Response shape:
          needs_registration: true  → no device bound yet, client must run OTP flow
          needs_registration: false → device already bound, client proceeds to dashboard
        """
        user_repo = UserRepository()
        normalized_email = login_data.email.strip().lower()
        user_data = await user_repo.get_by_id(normalized_email)

        ip_address = request.client.host if request and request.client else "Unknown"
        user_agent = request.headers.get("User-Agent", "Unknown") if request else "Unknown"
        metadata = {"device": user_agent, "role": "student"}

        if not user_data or user_data.get("role") != "student":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials",
            )

        primary_id = normalized_email

        if "password_hash" in user_data and not await verify_password_async(
            login_data.password, user_data["password_hash"]
        ):
            await AuditService.log_action(
                actor_id=primary_id,
                action_type="LOGIN_FAILED",
                resource="AUTH",
                resource_id=primary_id,
                details={"reason": "Invalid password", **metadata},
                ip_address=ip_address,
            )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password")

        if user_data.get("account_locked"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "ACCOUNT_LOCKED",
                    "message": "Account locked by administrator.",
                },
            )

        device_id = login_data.device_id
        device_fp = login_data.device_fingerprint if hasattr(login_data, "device_fingerprint") else None

        is_registered = user_data.get("is_registered", False)
        registered_fp = user_data.get("device_fingerprint")
        registered_did = user_data.get("device_id")

        if is_registered and registered_fp and device_fp:
            if registered_fp == device_fp and registered_did == device_id:
                # Same device — normal login
                await user_repo.update_user(primary_id, {
                    "last_login": datetime.now(timezone.utc),
                })

                await AuditService.log_action(
                    actor_id=primary_id,
                    action_type="LOGIN_SUCCESS",
                    resource="AUTH",
                    resource_id=primary_id,
                    details={**metadata},
                    ip_address=ip_address,
                )

                profile_data = user_data.copy()
                if "password_hash" in profile_data:
                    del profile_data["password_hash"]

                student_info = await StudentService.get_full_profile(primary_id)
                if student_info and "error" not in student_info:
                    profile_data.update(student_info)

                return {
                    "success": True,
                    "needs_registration": False,
                    "user": profile_data,
                    "next_screen": "DASHBOARD",
                }
            else:
                # Different device — trigger last-login-wins
                old_uid = user_data.get("firebase_uid")
                if old_uid:
                    from app.services.auth.token_blacklist_service import TokenBlacklistService
                    try:
                        await TokenBlacklistService.revoke_all_user_tokens(
                            uid=old_uid,
                            ttl_seconds=settings.JWT_EXPIRES_IN,
                        )
                    except Exception:
                        logger.warning(
                            "Old token revocation skipped for uid=%s (infrastructure issue), "
                            "last-login-wins proceeding.", old_uid,
                        )

                await user_repo.update_user(primary_id, {
                    "device_fingerprint": device_fp,
                    "device_id": device_id,
                    "last_device_registration_at": datetime.now(timezone.utc),
                    "last_login": datetime.now(timezone.utc),
                })

                await AuditService.log_action(
                    actor_id=primary_id,
                    action_type="LAST_LOGIN_WINS_KICK_OLD",
                    resource="AUTH",
                    resource_id=primary_id,
                    details={
                        "old_fp": registered_fp,
                        "new_fp": device_fp,
                        "old_device": registered_did,
                        "new_device": device_id,
                        **metadata,
                    },
                    ip_address=ip_address,
                )

                profile_data = user_data.copy()
                if "password_hash" in profile_data:
                    del profile_data["password_hash"]

                student_info = await StudentService.get_full_profile(primary_id)
                if student_info and "error" not in student_info:
                    profile_data.update(student_info)

                return {
                    "success": True,
                    "needs_registration": False,
                    "device_swapped": True,
                    "user": profile_data,
                    "next_screen": "DASHBOARD",
                }

        # NOT registered — need to run OTP + device binding flow
        uid = user_data.get("firebase_uid")
        if not uid:
            uid = await AuthService._ensure_firebase_uid(
                primary_id, normalized_email, login_data.password, user_repo
            )

        await user_repo.update_user(primary_id, {
            "last_login": datetime.now(timezone.utc),
        })

        await AuditService.log_action(
            actor_id=primary_id,
            action_type="LOGIN_NEEDS_REGISTRATION",
            resource="AUTH",
            resource_id=primary_id,
            details={**metadata},
            ip_address=ip_address,
        )

        profile_data = user_data.copy()
        if "password_hash" in profile_data:
            del profile_data["password_hash"]

        student_info = await StudentService.get_full_profile(primary_id)
        if student_info and "error" not in student_info:
            profile_data.update(student_info)

        return {
            "success": True,
            "needs_registration": True,
            "firebase_uid": uid,
            "email": normalized_email,
            "user": profile_data,
            "next_screen": "REGISTRATION",
        }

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

        # 3. HARDWARE BINDING GATE (v4.2 Strict Last-Login-Wins)
        # Every new login on a registered device revokes the old session immediately.
        # No admin permit needed for legitimate re-login; any mismatch is treated as
        # a new device taking over. The old device is kicked out.
        registered_fp = user_data.get("device_fingerprint")
        registered_did = user_data.get("device_id")

        if registered_fp and login_data.device_info:
            current_fp = login_data.device_info.device_fingerprint
            current_did = login_data.device_info.device_id

            if registered_fp != current_fp or registered_did != current_did:
                # ----------------------------------------------------------------
                # Last-Login-Wins: New device detected — revoke old session
                # and bind the account to the new device.
                # ----------------------------------------------------------------
                old_uid = user_data.get("firebase_uid") or uid

                # Step A: Revoke all tokens for the OLD device / session
                from app.services.auth.token_blacklist_service import TokenBlacklistService

                await TokenBlacklistService.revoke_all_user_tokens(
                    uid=old_uid,
                    ttl_seconds=settings.JWT_EXPIRES_IN,
                )
                logger.warning(
                    "Last-Login-Wins: Old session revoked for user %s (old_uid=%s, new_device=%s)",
                    primary_id,
                    old_uid,
                    current_did,
                )

                # Step B: Rewrite device binding in Firestore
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
                    "last_device_registration_at": datetime.now(timezone.utc),
                    "permit_swap": False,
                    "bypass_cooldown_until": None,
                    "updated_at": datetime.now(timezone.utc),
                }
                await user_repo.update_user(primary_id, new_device_data)

                # Step C: Audit trail
                await AuditService.log_action(
                    actor_id=primary_id,
                    action_type="LAST_LOGIN_WINS_KICK_OLD",
                    resource="AUTH",
                    resource_id=primary_id,
                    details={
                        "old_fp": registered_fp,
                        "new_fp": current_fp,
                        "old_device": registered_did,
                        "new_device": current_did,
                        "old_uid": old_uid,
                        "method": "strict_last_login_wins",
                        **metadata,
                    },
                    ip_address=ip_address,
                )

                # Reload user_data with updated binding for token generation below
                user_data.update(new_device_data)
                logger.info("Last-Login-Wins device swap complete for user %s", primary_id)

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
        update_payload = {"firebase_uid": uid, "last_login": datetime.now(timezone.utc)}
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
        # that was set on the old UID so the NEW session is not blocked.
        if uid and registered_fp and login_data.device_info:
            if registered_fp != login_data.device_info.device_fingerprint or \
               registered_did != login_data.device_info.device_id:
                from app.services.auth.token_blacklist_service import TokenBlacklistService
                await TokenBlacklistService.clear_user_revocation(uid)

        return TokenResponse(
            access_token=create_access_token(token_data),
            refresh_token=create_refresh_token(token_data),
            token_type="bearer",
            expires_in=settings.JWT_EXPIRES_IN,
            user=profile_data,
        )

    @staticmethod
    async def refresh_access_token(refresh_token: str) -> TokenResponse:
        """Refresh access token using a valid refresh token (with rotation)."""
        payload = decode_token(refresh_token)
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid refresh token")

        user_id = payload.get("sub")
        role = payload.get("role")
        old_jti = payload.get("jti")

        token_data = {"sub": user_id, "role": role, "id": user_id}
        if payload.get("section_id"):
            token_data["section_id"] = payload.get("section_id")

        from app.services.auth.token_blacklist_service import TokenBlacklistService
        from datetime import datetime, timedelta, timezone

        if old_jti:
            await TokenBlacklistService.blacklist_token(
                jti=old_jti,
                expires_at=datetime.now(timezone.utc) + timedelta(seconds=settings.JWT_REFRESH_EXPIRES_IN),
            )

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
        from app.services.auth.registration_service import RegistrationService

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
            from app.core.security import create_reset_token
            return create_reset_token(
                data={"sub": primary_id},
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
            from app.core.security import decode_reset_token
            payload = decode_reset_token(reset_token)
            if payload.get("type") != "password_reset":
                logger.error(f"RESET_FAILED: Invalid token type {payload.get('type')}")
                return False

            user_id = payload.get("sub")
            jti = payload.get("jti")
            token_exp = payload.get("exp")
            logger.info(f"RESET_DEBUG: Attempting update for user_id: {user_id}")
            user_repo = UserRepository()

            user_data = await user_repo.get_by_id(user_id)
            if not user_data:
                logger.error(f"RESET_FAILED: User {user_id} not found")
                return False

            firebase_uid = user_data.get("firebase_uid")

            if firebase_uid:
                from firebase_admin import auth as firebase_auth
                from google.cloud.firestore import DELETE_FIELD

                from app.core.firebase import SERVER_TIMESTAMP, db

                firebase_auth.update_user(firebase_uid, password=new_password)
                user_ref = db.collection("users").document(user_id)
                await user_ref.update({
                    "password_hash": DELETE_FIELD,
                    "updated_at": SERVER_TIMESTAMP,
                })
                logger.info(f"RESET: Password updated in Firebase Auth for user {user_id}")
            else:
                hashed_password = await get_password_hash_async(new_password)
                await user_repo.update_user(user_id, {"password_hash": hashed_password})
                logger.info(f"RESET: Password updated in Firestore for user {user_id}")

            # Blacklist the reset token JTI to prevent reuse
            if jti:
                from datetime import datetime
                expires_at = datetime.fromtimestamp(token_exp) if token_exp else (datetime.now(timezone.utc) + timedelta(minutes=15))
                from app.services.auth.token_blacklist_service import TokenBlacklistService
                await TokenBlacklistService.blacklist_token(jti, expires_at)
                logger.info(f"RESET: Reset token JTI {jti} blacklisted")

            await AuditService.log_action(
                actor_id=user_id,
                action_type="PASSWORD_RESET_COMPLETED",
                resource="AUTH",
                resource_id=user_id,
                details={"updated_via": "firebase_auth" if firebase_uid else "firestore_hash"},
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
