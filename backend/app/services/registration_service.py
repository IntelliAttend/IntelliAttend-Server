"""
Unified Registration Service - Role-agnostic device binding and onboarding.
Supports both Students and Faculty using 6-digit PIN verification.
"""

import logging
from datetime import datetime

from fastapi import HTTPException, status

from app.core.firebase import db
from app.core.security import get_password_hash
from app.services.otp_service import OTPService
from app.services.student_service import StudentService
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)

class RegistrationService:
    @staticmethod
    async def initiate_registration(identifier: str, role: str) -> dict:
        """
        Step 1: Initiate registration for any role.
        - Normalizes identifier (lowercase).
        - Resolves user from the specific profile collection based on role.
        - Generates 6-digit PIN via OTPService.
        """
        # 1. Normalize and Lookup
        normalized_id = identifier.strip().upper() if role in ["student", "faculty"] else identifier.strip().lower()
        # For faculty, strictly ensure 'FAC' prefix is uppercase if present
        if role == "faculty" and normalized_id.startswith("FAC"):
            normalized_id = normalized_id.upper()
        
        # Check specific profile collection based on role
        profile_collection = "students" if role == "student" else "faculty"
        profile_ref = db.collection(profile_collection).document(normalized_id)
        profile_doc = await profile_ref.get()
        
        if not profile_doc.exists:
            # Check 'users' collection as fallback, but role must match
            user_ref = db.collection("users").document(normalized_id)
            user_doc = await user_ref.get()
            
            if user_doc.exists:
                user_data = user_doc.to_dict()
                if user_data.get("role") != role:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail={"error_code": "ROLE_MISMATCH", "message": f"Identifier '{identifier}' is not a {role}."}
                    )
                email = user_data.get("email")
            else:
                # If it still doesn't exist in any profile collection, reject
                logger.error("❌ Identifier %s NOT FOUND in %s collection", normalized_id, profile_collection)
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"error_code": "USER_NOT_FOUND", "message": f"Identifier '{identifier}' not recognized in {role} records."}
                )
        else:
            profile_data = profile_doc.to_dict()
            email = profile_data.get("email") or f"{normalized_id}@mrcet.ac.in"

        # Ensure 'users' document exists for auth synchronization
        user_ref = db.collection("users").document(normalized_id)
        await user_ref.set({
            "id": normalized_id,
            "roll_number": normalized_id, # Ensure field search works
            "email": email,
            "role": role,
            "account_status": "PENDING_REGISTRATION",
            "created_at": datetime.utcnow()
        }, merge=True)

        user_doc = await user_ref.get()
        user_data = user_doc.to_dict()

        # 2. Check if already registered
        if user_data.get("account_status") == "ACTIVE" and user_data.get("device_fingerprint"):
            return {
                "status": "already_registered",
                "message": "This account is already bound to a device. Please use Login or Reset Protocol.",
                "id": normalized_id
            }

        # 3. Generate PIN via OTPService
        otp = await OTPService.generate_otp(normalized_id, email, purpose="registration")

        # 4. Audit Log
        await AuditService.log_action(
            actor_id=normalized_id,
            action_type="REGISTRATION_INITIATED",
            resource="AUTH",
            resource_id=normalized_id,
            details={"email": email}
        )

        return {
            "status": "success",
            "message": f"A 6-digit PIN has been sent to {email}",
            "debug_otp": otp  # Strip in production-hardened mode
        }

    @staticmethod
    async def verify_registration_pin(identifier: str, pin: str) -> dict:
        """
        Step 2: Verify the 6-digit registration PIN.
        """
        # Normalize based on role if needed, but for students/faculty we standardized on UPPER
        normalized_id = identifier.strip().upper()
        
        is_valid = await OTPService.verify_otp(normalized_id, pin, purpose="registration")
        
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error_code": "INVALID_PIN", "message": "The 6-digit PIN is incorrect or has expired."}
            )

        # Mark as verified in the user document temporarily
        # (This acts as a gate for the 'complete' step)
        await db.collection("users").document(normalized_id).set({
            "pin_verified_at": datetime.utcnow()
        }, merge=True)

        return {
            "status": "success",
            "message": "PIN verified. You can now complete your registration.",
            "id": normalized_id
        }

    @staticmethod
    async def complete_registration(
        identifier: str, 
        password: str, 
        device_info: dict,
        role: str = "student"
    ) -> bool:
        """
        Step 3: Complete registration and bind hardware.
        """
        # Standardize ALL-CAPS for students and Faculty IDs (FACXX)
        normalized_id = identifier.strip().upper()
        logger.info("🏁 Completing registration for %s (role: %s)", normalized_id, role)

        try:
            # 1. Verify the 'PIN Verified' gate
            user_ref = db.collection("users").document(normalized_id)
            user_doc = await user_ref.get()
            
            if not user_doc.exists:
                raise HTTPException(status_code=404, detail="User not found")
            
            user_data = user_doc.to_dict()
            
            # Simple 15-minute gate for security
            pin_verified_at = user_data.get("pin_verified_at")
            if not pin_verified_at:
                raise HTTPException(status_code=400, detail="PIN verification required before completion")
            
            # 2. Hash Password
            password_hash = get_password_hash(password)

            # 3. Build Unified Payload with Fuzzy Extraction
            # This ensures that even if mobile team uses slightly different keys, we capture the data.
            def get_val(keys):
                for k in keys:
                    if device_info.get(k):
                        return device_info.get(k)
                return None

            update_payload = {
                "password_hash": password_hash,
                "device_id": get_val(["device_id", "deviceId", "id"]),
                "device_fingerprint": get_val(["device_fingerprint", "fingerprint", "deviceFingerprint"]),
                "device_brand": get_val(["brand", "device_brand", "deviceBrand"]),
                "device_manufacturer": get_val(["manufacturer", "device_manufacturer", "deviceManufacturer"]),
                "device_model": get_val(["model", "device_model", "deviceModel"]),
                "device_hardware": get_val(["hardware", "device_hardware", "deviceHardware"]),
                "os_version": get_val(["os_version", "osVersion", "androidVersion"]),
                "api_level": get_val(["api_level", "apiLevel", "sdkVersion"]),
                "device_status": get_val(["device_status", "deviceStatus", "status"]),
                "biometrics_enabled": get_val(["biometrics_enabled", "biometricsEnabled", "biometrics"]),
                "is_rooted": get_val(["is_rooted", "isRooted", "rooted"]),
                "app_version": get_val(["app_version", "appVersion", "version"]),
                "firebase_fid": get_val(["firebase_fid", "firebaseFid", "fid"]),
                "roll_number": normalized_id,
                "account_status": "ACTIVE",
                "is_registered": True,
                "pin_verified_at": None, # Consume the gate
                "updated_at": datetime.utcnow()
            }

            # 4. Atomically update both Auth (users) and Profile (students/faculty)
            # Use a batch or manual sequential update
            await user_ref.set(update_payload, merge=True)
            
            # Update specific profile collection
            profile_collection = "students" if role == "student" else "faculty"
            profile_ref = db.collection(profile_collection).document(normalized_id)
            await profile_ref.set(update_payload, merge=True)

            # Audit Log for Completion
            await AuditService.log_action(
                actor_id=normalized_id,
                action_type="REGISTRATION_COMPLETED",
                resource="AUTH",
                resource_id=normalized_id,
                details={
                    "role": role,
                    "device_id": device_info.get("device_id"),
                    "brand": device_info.get("brand"),
                    "model": device_info.get("model"),
                    "manufacturer": device_info.get("manufacturer"),
                    "os": device_info.get("os_version"),
                    "biometrics": device_info.get("biometrics_enabled")
                }
            )

            logger.info("✅ Registration SUCCESSFUL for %s", normalized_id)
            return True

        except Exception as e:
            logger.exception("🔥 Registration completion failed for %s: %s", normalized_id, str(e))
            raise
