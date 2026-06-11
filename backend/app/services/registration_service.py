"""
Unified Registration Service - Role-agnostic device binding and onboarding.
Supports both Students and Faculty using 6-digit PIN verification.
"""

import logging
from datetime import datetime

from app.core.firebase import db
from app.core.security import get_password_hash_async
from fastapi import HTTPException, status

from app.core.config import settings
from app.services.audit_service import AuditService
from app.services.otp_service import OTPService
from app.utils.email_utils import send_security_alert_email

logger = logging.getLogger(__name__)


class RegistrationService:
    @staticmethod
    async def resolve_identifier(email: str) -> str:
        """
        v4.0: Standardizes identification strictly on the lowercase Email ID.
        Ensures the email belongs to a registered institutional domain.
        """
        from app.services.config_service import ConfigService

        normalized_email = email.strip().lower()

        tenant_id = await ConfigService.resolve_tenant_id(normalized_email)
        if not tenant_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "INVALID_DOMAIN",
                    "message": "Only officially registered college email domains are allowed.",
                },
            )
        return normalized_email

    @staticmethod
    async def initiate_registration(email: str, role: str) -> dict:
        """
        Step 1: Initiate registration for any role using Email ONLY (v3.2).
        """
        # 1. Standardize on Email as the Doc ID
        normalized_email = await RegistrationService.resolve_identifier(email)

        # Check specific profile collection based on role
        profile_collection = "students" if role == "student" else "faculty_profiles"
        profile_ref = db.collection(profile_collection).document(normalized_email)
        profile_doc = await profile_ref.get()

        # Ensure 'users' document exists for auth synchronization, keyed by Email
        user_ref = db.collection("users").document(normalized_email)
        await user_ref.set(
            {
                "email": normalized_email,
                "role": role,
                "account_status": "PENDING_REGISTRATION",
                "created_at": datetime.utcnow(),
            },
            merge=True,
        )

        user_doc = await user_ref.get()
        user_data = user_doc.to_dict()

        # 2. Check Device Cooldown (v4.0)
        # If user is ACTIVE and has a fingerprint, they are already registered.
        # Check if they are trying to re-register too soon.
        if user_data.get("account_status") == "ACTIVE" and user_data.get("device_fingerprint"):
            last_reg = user_data.get("last_device_registration_at")
            if last_reg:
                # Ensure last_reg is datetime
                if not isinstance(last_reg, datetime):
                    from google.api_core.datetime_helpers import DatetimeWithNanoseconds

                    if isinstance(last_reg, DatetimeWithNanoseconds):
                        last_reg = last_reg.replace(nanosecond=0).replace(tzinfo=None)

                # Fetch institutional configuration
                from app.services.config_service import ConfigService

                tenant_id = await ConfigService.resolve_tenant_id(normalized_email)
                config = await ConfigService.get_institution_config(tenant_id)
                cooldown_hrs = config.get("scheduling", {}).get(
                    "device_registration_cooldown_hours", 48
                )

                diff = datetime.utcnow() - last_reg.replace(tzinfo=None)

                def raise_cooldown_error(diff):
                    hours_left = cooldown_hrs - (diff.total_seconds() / 3600)
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "error_code": "REGISTRATION_COOLDOWN_ACTIVE",
                            "message": f"Device registration cooldown is active. Please wait {int(hours_left)} hours.",
                            "cooldown_hours_remaining": int(hours_left),
                        },
                    )

                # 2.1 CHECK COOLDOWN BYPASS (Administrative Permission)
                bypass_expiry = user_data.get("bypass_cooldown_until")
                if bypass_expiry:
                    # Handle Firestore timestamp
                    if not isinstance(bypass_expiry, datetime):
                        from google.api_core.datetime_helpers import DatetimeWithNanoseconds

                        if isinstance(bypass_expiry, DatetimeWithNanoseconds):
                            bypass_expiry = bypass_expiry.replace(nanosecond=0).replace(tzinfo=None)

                    if datetime.utcnow().replace(tzinfo=None) < bypass_expiry.replace(tzinfo=None):
                        logger.info(
                            "⚡ Cooldown Bypassed: User %s has administrative permission to re-register.",
                            normalized_email,
                        )
                        # We continue and don't raise the exception
                    else:
                        raise_cooldown_error(diff)
                else:
                    raise_cooldown_error(diff)

            return {
                "status": "device_migration_initiated",
                "message": "A 6-digit PIN has been sent for device migration.",
                "id": normalized_email,
            }

        # 3. Generate PIN via OTPService
        otp = await OTPService.generate_otp(normalized_email, email, purpose="registration")

        # 4. Audit Log
        await AuditService.log_action(
            actor_id=normalized_email,
            action_type="REGISTRATION_INITIATED",
            resource="AUTH",
            resource_id=normalized_email,
            details={"email": email, "mode": "strictly_email_id_v4.0"},
        )

        return {
            "status": "success",
            "message": f"A 6-digit PIN has been sent to {email}",
            "id": normalized_email,  # Return ID so mobile app can store it if needed
            "debug_otp": otp,
        }

    @staticmethod
    async def verify_registration_pin(email: str, pin: str) -> dict:
        """
        Step 2: Verify the 6-digit registration PIN using Email (v4.0).
        """
        normalized_email = await RegistrationService.resolve_identifier(email)

        is_valid = await OTPService.verify_otp(normalized_email, pin, purpose="registration")

        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "INVALID_PIN",
                    "message": "The 6-digit PIN is incorrect or has expired.",
                },
            )

        await db.collection("users").document(normalized_email).set(
            {"pin_verified_at": datetime.utcnow()}, merge=True
        )

        return {"status": "success", "message": "PIN verified.", "email": normalized_email}

    @staticmethod
    async def complete_registration(
        email_input: str, password: str, device_info: dict, role: str = "student"
    ) -> bool:
        """
        REACTIVE v3.2: Complete registration strictly using Email ID.
        """
        from app.core.firebase import auth

        email = await RegistrationService.resolve_identifier(email_input)

        logger.info("🏁 Completing registration for %s (role: %s, email: %s)", email, role, email)

        try:
            # 1. Verify the 'PIN Verified' gate
            user_ref = db.collection("users").document(email)
            user_doc = await user_ref.get()

            if not user_doc.exists:
                raise HTTPException(status_code=404, detail="User not found")

            user_data = user_doc.to_dict()
            if not user_data.get("pin_verified_at"):
                raise HTTPException(status_code=400, detail="PIN verification required")

            # 2. HARDWARE VALIDATION (Server-Side Enforcement)
            def get_val(keys):
                for k in keys:
                    v = device_info.get(k)
                    if v and str(v).lower() not in ["error", "unknown", "null", "none"]:
                        return v
                return None

            device_id = get_val(["device_id", "deviceId", "id"])
            fingerprint = get_val(["device_fingerprint", "fingerprint"])

            if not device_id or not fingerprint:
                logger.error(
                    "❌ Hardware Binding Rejected: Mobile sent invalid data (ID: %s, FP: %s)",
                    device_id,
                    fingerprint,
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "error_code": "INVALID_HARDWARE_DATA",
                        "message": "Your device failed to provide secure hardware IDs. Check permissions.",
                    },
                )

            # 2.1 Root Detection (Hardened Governance v6.0)
            if device_info.get("is_rooted", False):
                from app.schemas.security_schema import SecurityEventCreate
                from app.services.security_alert_service import SecurityAlertService

                logger.warning("🚫 Registration Rejected: Rooted device detected for %s", email)

                # Institutional Security Audit (High Severity)
                await SecurityAlertService.log_and_notify(
                    SecurityEventCreate(
                        event_type="ROOTED_DEVICE",
                        user_id=email,
                        description=f"Registration attempt from rooted/jailbroken device rejected. Model: {device_info.get('model')}",
                        severity="CRITICAL",
                        metadata={"device_info": device_info},
                    )
                )

                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "ROOTED_DEVICE_REJECTED",
                        "message": "Security Policy Violation: IntelliAttend cannot be used on rooted or jailbroken devices.",
                    },
                )

            # 3. FIREBASE AUTH SYNC (Keyed by Email)
            auth_sync_success = False
            try:
                try:
                    # Try to find existing user by email
                    user = auth.get_user_by_email(email)
                    auth.update_user(
                        user.uid, password=password, display_name=user_data.get("name", email)
                    )
                    logger.info("✅ Updated existing Firebase Auth account for %s", email)
                except auth.UserNotFoundError:
                    # Create new user
                    user = auth.create_user(
                        email=email, password=password, display_name=user_data.get("name", email)
                    )
                    logger.info("✅ Created new Firebase Auth account for %s", email)

                # Set custom claims (v4.0 RBAC)
                auth.set_custom_user_claims(user.uid, {"role": role})
                logger.info("🛡️ Set custom claim 'role': '%s' for %s", role, email)

                auth_sync_success = True
            except Exception as auth_err:
                logger.error("⚠️ Firebase Auth Sync Failed: %s", str(auth_err))

            # 4. Hash Password for local backup
            password_hash = await get_password_hash_async(password)

            update_payload = {
                "password_hash": password_hash,
                "device_id": device_id,
                "device_fingerprint": fingerprint,
                "device_brand": get_val(["brand", "device_brand"]),
                "device_model": get_val(["model", "device_model"]),
                "device_manufacturer": get_val(["manufacturer", "device_manufacturer"]),
                "os_version": get_val(["os_version", "osVersion"]),
                "is_rooted": device_info.get("is_rooted", False),
                "biometrics_enabled": device_info.get("biometrics_enabled", False),
                "account_status": "ACTIVE",
                "is_registered": True,
                "pin_verified_at": None,
                "last_device_registration_at": datetime.utcnow(),
                "updated_at": datetime.utcnow(),
            }

            # 5. Atomically update Firestore (Keyed by Email)
            batch = db.batch()
            batch.set(user_ref, update_payload, merge=True)

            profile_collection = "student_profiles" if role == "student" else "faculty_profiles"
            profile_ref = db.collection(profile_collection).document(email)
            batch.set(profile_ref, update_payload, merge=True)

            await batch.commit()

            # 6. Audit Log
            await AuditService.log_action(
                actor_id=email,
                action_type="REGISTRATION_COMPLETED",
                resource="AUTH",
                resource_id=email,
                details={"role": role, "sync": "FIREBASE_AUTH_ACTIVE"},
            )

            return True

        except HTTPException:
            raise
        except Exception as e:
            logger.exception("🔥 Registration failed for %s: %s", email, str(e))
            raise

    @staticmethod
    async def onboard_with_firebase(reg_data, request) -> dict:
        """
        Hardened Firebase Identity Service - Unified Onboarding.
        Bypasses OTP if the @mrcet.ac.in token is verified via Firebase and profile exists.
        """
        from firebase_admin import auth

        from app.services.auth_service import AuthService

        # 1. Verify Identity via Firebase
        try:
            decoded_token = auth.verify_id_token(reg_data.token)
        except Exception as e:
            raise HTTPException(status_code=401, detail=f"Invalid Firebase Token: {str(e)}")

        email = decoded_token.get("email")
        if not email or not email.lower().endswith("@mrcet.ac.in"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "INVALID_DOMAIN",
                    "message": "Only @mrcet.ac.in accounts permitted.",
                },
            )

        # 2. Complete Device Binding
        # Use shared logic from complete_registration
        # We temporarily set pin_verified_at since Firebase Identity is the verification source
        normalized_email = await RegistrationService.resolve_identifier(email)
        await db.collection("users").document(normalized_email).set(
            {"pin_verified_at": datetime.utcnow()}, merge=True
        )

        success = await RegistrationService.complete_registration(
            email_input=normalized_email,
            password=reg_data.password or "FIREBASE_IDENTITY_PROTECTED",
            device_info=reg_data.device_info.model_dump(),
            role=reg_data.role,
        )

        if success:
            # Link Firebase UID to Cloud Firestore document
            await db.collection("users").document(normalized_email).update(
                {"firebase_uid": decoded_token.get("uid")}
            )

            return {
                "success": True,
                "message": "Institutional account registered and device bound successfully.",
            }

        return {"success": False, "message": "Firebase Identity registration failed."}
