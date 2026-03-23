"""
Unified Auth Service - Static-method pattern with repository integration
Handles JWT generation, user verification, and Firebase integration.
"""

import logging
import hashlib
from datetime import timedelta

from fastapi import HTTPException, Request, status
from firebase_admin import auth

from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
    verify_password,
)
from app.repositories.user_repository import UserRepository
from app.schemas.auth_schema import FirebaseLoginRequest, LoginRequest, TokenResponse
from app.services.audit_service import AuditService
from app.services.otp_service import OTPService
from app.services.student_service import StudentService

logger = logging.getLogger(__name__)

class AuthService:
    """Handle authentication and token management with static methods"""

    @staticmethod
    async def authenticate_user(login_data: LoginRequest, role: str, request: Request = None) -> TokenResponse:
        """Authenticate user and return JWT tokens"""
        user_repo = UserRepository()
        raw_id = login_data.user_id

        # Normalize user_id for students and faculty to handle mobile client inconsistencies
        if role == "student" or (role == "faculty" and raw_id.lower().startswith("fac")):
            normalized_user_id = raw_id.strip().upper()
        else:
            normalized_user_id = raw_id.strip()

        # Capture metadata
        ip_address = request.client.host if request and request.client else "Unknown"
        user_agent = request.headers.get("User-Agent", "Unknown") if request else "Unknown"
        metadata = {"device": user_agent, "role": role}

        user_data = None
        if role == "student":
            # For students, we standardize on ALL-CAPS Roll Numbers (e.g., 23N31A6645)
            # 1. Priority: Direct Document ID Lookup (Standardized)
            user_data = await user_repo.get_by_id(normalized_user_id)
            
            # 2. Fallback: Search by roll_number field
            if not user_data:
                user_data = await user_repo.get_user_by_roll_number(normalized_user_id)
        elif role == "faculty":
            # For faculty, we prioritize the new sequential FACXX ID
            user_data = await user_repo.get_by_id(normalized_user_id)
            if not user_data:
                user_data = await user_repo.get_user_by_email(user_id)
        else:
            # For other roles, use traditional ID/Email lookup
            user_data = await user_repo.get_by_id(user_id)
            if not user_data:
                user_data = await user_repo.get_user_by_email(user_id)

        # CRITICAL: Verify the role matches exactly what the endpoint expects
        if not user_data or user_data.get("role") != role:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid credentials for {role} role")

        # Determine primary ID
        primary_id = user_data.get("roll_number") if role == "student" else user_data.get("id")
        if not primary_id:
            primary_id = user_data.get("id")

        if "password_hash" in user_data and not verify_password(login_data.password, user_data["password_hash"]):
            await AuditService.log_action(
                actor_id=primary_id,
                action_type="LOGIN_FAILED",
                resource="AUTH",
                resource_id=primary_id,
                details={"reason": "Invalid password", **metadata},
                ip_address=ip_address
            )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password")

        # Log success for admins
        if role in ["admin", "super_admin"]:
            await AuditService.log_action(
                actor_id=primary_id,
                action_type="LOGIN_SUCCESS",
                resource="AUTH",
                resource_id=primary_id,
                details=metadata,
                ip_address=ip_address
            )

        token_data = {"sub": primary_id, "role": role, "id": primary_id}
        
        # Hardware binding: embed a hash of the device_id if provided
        if login_data.device_id:
            device_hash = hashlib.sha256(login_data.device_id.encode()).hexdigest()
            token_data["dhsh"] = device_hash
            metadata["device_id"] = login_data.device_id

        profile_data = user_data.copy()
        if "password_hash" in profile_data:
            del profile_data["password_hash"]

        if role == "student":
            student_info = await StudentService.get_full_profile(primary_id)
            if student_info and "error" not in student_info:
                token_data["section_id"] = student_info.get("section_id")
                profile_data.update(student_info)
            elif user_data.get("section_id"):
                token_data["section_id"] = user_data["section_id"]

        return TokenResponse(
            access_token=create_access_token(token_data),
            refresh_token=create_refresh_token(token_data),
            token_type="bearer",
            expires_in=settings.JWT_EXPIRES_IN,
            user=profile_data
        )

    @staticmethod
    async def authenticate_with_firebase(login_data: FirebaseLoginRequest, request: Request = None) -> TokenResponse:
        """Authenticate using Firebase token and upsert user"""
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

        user_data = {
            "email": email,
            "role": login_data.role,
            "phone_number": decoded_token.get("phone_number"),
            "firebase_uid": uid,
        }

        primary_id = uid
        if login_data.role == "student":
            if email and "@mrcet.ac.in" in email.lower():
                primary_id = email.split("@")[0].upper()
                user_data["roll_number"] = primary_id
            else:
                existing_by_uid = await user_repo.get_user_by_firebase_uid(uid)
                if existing_by_uid and existing_by_uid.get("roll_number"):
                    primary_id = existing_by_uid["roll_number"]
                elif existing_by_uid:
                    primary_id = existing_by_uid.get("id", uid)

        existing_user = await user_repo.get_by_id(primary_id)
        if existing_user:
            await user_repo.update_user(primary_id, user_data)
        else:
            await user_repo.create_user(user_data, user_id=primary_id)

        await AuditService.log_action(
            actor_id=primary_id,
            action_type="LOGIN_SUCCESS",
            resource="AUTH",
            resource_id=primary_id,
            details=metadata,
            ip_address=ip_address
        )

        token_data = {"sub": primary_id, "role": login_data.role, "id": primary_id}
        profile_data = user_data.copy()
        if "password_hash" in profile_data:
            del profile_data["password_hash"]

        if login_data.role == "student":
            student_info = await StudentService.get_full_profile(primary_id)
            if student_info and "error" not in student_info:
                token_data["section_id"] = student_info.get("section_id")
                profile_data.update(student_info)

        return TokenResponse(
            access_token=create_access_token(token_data),
            refresh_token=create_refresh_token(token_data),
            token_type="bearer",
            expires_in=settings.JWT_EXPIRES_IN,
            user=profile_data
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
            expires_in=settings.JWT_EXPIRES_IN
        )

    @staticmethod
    async def initiate_password_reset(user_id: str, email: str | None = None) -> bool:
        """Initiate password reset: Generate a 6-digit PIN."""
        user_repo = UserRepository()
        
        # Normalize user_id (Students/FACXX should be All-Caps)
        normalized_id = user_id.strip().upper() if (user_id[0].isdigit() or user_id.upper().startswith("FAC")) else user_id.strip()

        # Try finding user
        user_data = await user_repo.get_by_id(normalized_id)
        if not user_data:
            user_data = await user_repo.get_user_by_roll_number(normalized_id)
            if not user_data:
                user_data = await user_repo.get_user_by_email(normalized_id)

        if not user_data:
            await AuditService.log_action(
                actor_id=normalized_id,
                action_type="PASSWORD_RESET_FAILED",
                resource="AUTH",
                resource_id=normalized_id,
                details={"reason": "User not found"}
            )
            return False

        # Verify email: If email was provided in request, check it. 
        # Otherwise, use the one from user_data if it exists.
        target_email = email.strip().lower() if email else user_data.get("email", "").strip().lower()
        
        if not target_email:
            logger.warning("❌ No email found for user %s during password reset", normalized_id)
            return False

        if email and user_data.get("email", "").strip().lower() != email.strip().lower():
            await AuditService.log_action(
                actor_id=normalized_id,
                action_type="PASSWORD_RESET_FAILED",
                resource="AUTH",
                resource_id=normalized_id,
                details={"reason": "Email mismatch"}
            )
            return False

        # Proceed with generation using target_email
        otp_service = OTPService()
        otp = await otp_service.generate_otp(normalized_id, purpose="password_reset", email=target_email)

        await AuditService.log_action(
            actor_id=normalized_id, # Use normalized_id as actor_id for consistency with lookup
            action_type="PASSWORD_RESET_OTP_REQUESTED",
            resource="AUTH",
            resource_id=normalized_id,
            details={"email": target_email}
        )

        return True

    @staticmethod
    async def verify_password_reset_otp(user_id: str, otp: str) -> str | None:
        """Verify the 6-digit PIN and return a temporary reset token."""
        user_repo = UserRepository()
        # Normalize
        normalized_id = user_id.strip().upper() if (user_id[0].isdigit() or user_id.upper().startswith("FAC")) else user_id.strip()
        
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
                details={"purpose": "password_reset"}
            )
            return create_access_token(
                data={"sub": primary_id, "type": "password_reset_action"},
                expires_delta=timedelta(minutes=15)
            )
            
        await AuditService.log_action(
            actor_id=primary_id,
            action_type="OTP_VERIFICATION_FAILED",
            resource="AUTH",
            resource_id=primary_id,
            details={"purpose": "password_reset"}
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
            hashed_password = get_password_hash(new_password)
            await user_repo.update_user(user_id, {"password_hash": hashed_password})

            logger.info(f"RESET_SUCCESS: Password updated for user {user_id}")
            await AuditService.log_action(
                actor_id=user_id,
                action_type="PASSWORD_RESET_COMPLETED",
                resource="AUTH",
                resource_id=user_id,
                details={}
            )
            return True
        except Exception as e:
            logger.error(f"RESET_COMPLETE_FAILED: {str(e)}", exc_info=True)
            await AuditService.log_action(
                actor_id="UNKNOWN",
                action_type="PASSWORD_RESET_COMPLETION_FAILED",
                resource="AUTH",
                resource_id="UNKNOWN",
                details={"error": str(e)}
            )
            return False
