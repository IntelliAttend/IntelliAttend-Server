"""
Unified Registration Service - Role-agnostic device binding and onboarding.
Supports both Students and Faculty using 6-digit PIN verification.
"""

import logging
from datetime import datetime, timezone

from fastapi import HTTPException, status

from app.core.config import settings
from app.core.firebase import db
from app.core.security import get_password_hash_async
from google.cloud.firestore_v1.base_query import FieldFilter
from app.services.monitoring.audit_service import AuditService
from app.services.auth.otp_service import OTPService
from app.utils.email_utils import send_security_alert_email

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────
# Identity collection standardization (Part A of the cross-team plan).
# Canonical collections are `faculties` / `students`. The legacy names
# `faculty_profiles` / `student_profiles` are kept ONLY for dual-write during
# the migration window so existing clients that still read them keep working.
# After the soak period, the deprecated names will be denied via Firestore
# Rules and removed from this file.
# ──────────────────────────────────────────────────────────────────────────

CANONICAL_PROFILE_COLLECTIONS: dict[str, str] = {
    "student": "students",
    "faculty": "faculties",
}

LEGACY_PROFILE_COLLECTIONS: dict[str, str] = {
    "student": "student_profiles",
    "faculty": "faculty_profiles",
}


def _profile_collections_for(role: str) -> tuple[str, str]:
    """Return (canonical, legacy) collection names for the given role."""
    canonical = CANONICAL_PROFILE_COLLECTIONS.get(role, "faculties")
    legacy = LEGACY_PROFILE_COLLECTIONS.get(role, "faculty_profiles")
    return canonical, legacy


_PROFILE_FIELDS_TO_STRIP = {"password_hash"}


def _strip_sensitive_profile_fields(profile: dict) -> dict:
    """
    Return a copy of the profile safe to send back over the wire. The doc
    stores `password_hash` for local-auth fallback; clients must never see it.
    """
    return {k: v for k, v in profile.items() if k not in _PROFILE_FIELDS_TO_STRIP}


class RegistrationService:
    @staticmethod
    async def resolve_identifier(email: str) -> str:
        """
        v4.0: Standardizes identification strictly on the lowercase Email ID.
        Ensures the email belongs to a registered institutional domain.
        """
        from app.services.infra.config_service import ConfigService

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

        # Check the canonical profile collection (Part A standardization).
        # Reads always come from the canonical name (`students` / `faculties`).
        canonical_profile, _legacy_profile = _profile_collections_for(role)
        profile_ref = db.collection(canonical_profile).document(normalized_email)
        profile_doc = await profile_ref.get()

        # Ensure 'users' document exists for auth synchronization, keyed by Email
        user_ref = db.collection("users").document(normalized_email)
        await user_ref.set(
            {
                "email": normalized_email,
                "role": role,
                "account_status": "PENDING_REGISTRATION",
                "created_at": datetime.now(timezone.utc),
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
                from app.services.infra.config_service import ConfigService

                tenant_id = await ConfigService.resolve_tenant_id(normalized_email)
                config = await ConfigService.get_institution_config(tenant_id)
                cooldown_hrs = config.get("scheduling", {}).get(
                    "device_registration_cooldown_hours", 48
                )

                diff = datetime.now(timezone.utc) - last_reg.replace(tzinfo=None)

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

                    if datetime.now(timezone.utc).replace(tzinfo=None) < bypass_expiry.replace(tzinfo=None):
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
            "id": normalized_email,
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
            {"pin_verified_at": datetime.now(timezone.utc)}, merge=True
        )

        return {"status": "success", "message": "PIN verified.", "email": normalized_email}

    @staticmethod
    async def complete_registration(
        email_input: str,
        password: str,
        device_info: dict,
        role: str = "student",
        firebase_id_token: str | None = None,
    ) -> dict:
        """
        Part A v1: Complete registration strictly using Email ID.

        Returns the full profile dict so the caller (and the mobile client) can
        treat the server response as authoritative for the `is_registered` flag.

        Auth gating is role-aware:
          - Students keep the 6-digit PIN flow (`pin_verified_at` required).
          - Faculty MAY satisfy the gate by passing a valid Firebase ID token
            whose `email` claim matches the registration email. This unblocks
            the Faculty mobile app, which authenticates via Firebase Auth and
            never had a PIN to verify in the first place.

        The function is idempotent on email: if the canonical profile already
        has `is_registered=True`, it returns the existing profile with HTTP 200
        instead of raising a 409. The mobile client can re-issue the call after
        a flaky network without seeing a confusing error.
        """
        from app.core.firebase import auth

        email = await RegistrationService.resolve_identifier(email_input)
        canonical_profile, legacy_profile = _profile_collections_for(role)

        logger.info("🏁 Completing registration for %s (role: %s)", email, role)

        try:
            # 0. Idempotency short-circuit. If the canonical doc already says
            # the user is registered, return it as-is — do not re-run side
            # effects (Firebase Auth update, audit log). This makes /complete
            # safe to retry from a flaky mobile network.
            canonical_ref = db.collection(canonical_profile).document(email)
            existing_canonical = await canonical_ref.get()
            if existing_canonical.exists:
                existing_data = existing_canonical.to_dict() or {}
                if existing_data.get("is_registered") is True:
                    logger.info(
                        "↩️ Registration already complete for %s; returning existing profile",
                        email,
                    )
                    result = _strip_sensitive_profile_fields(existing_data)
                    existing_uid = existing_data.get("firebase_uid")
                    if existing_uid and not result.get("custom_token"):
                        try:
                            raw = auth.create_custom_token(existing_uid, developer_claims={"role": role})
                            if isinstance(raw, bytes):
                                raw = raw.decode("utf-8")
                            result["custom_token"] = raw
                        except Exception as e:
                            logger.warning("Failed to generate custom token for %s: %s", email, e)
                    return result

            # 1. Verify the auth gate FIRST before any Firestore lookup.
            # Any role: validate Firebase ID token (invalid/mismatched → reject early).
            # Fallback: validate pin_verified_at (checked after users doc fetch below).
            firebase_uid_from_token: str | None = None
            if firebase_id_token:
                try:
                    decoded = auth.verify_id_token(firebase_id_token)
                except Exception as token_err:
                    logger.warning(
                        "🚫 Firebase token rejected for %s: %s", email, token_err
                    )
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail={
                            "error_code": "INVALID_FIREBASE_TOKEN",
                            "message": "Firebase ID token is invalid or expired.",
                        },
                    ) from token_err

                token_email = (decoded.get("email") or "").strip().lower()
                if token_email != email:
                    logger.warning(
                        "🚫 Token email mismatch: token=%s, payload=%s",
                        token_email,
                        email,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "error_code": "TOKEN_EMAIL_MISMATCH",
                            "message": "Firebase token does not match the registration email.",
                        },
                    )

                firebase_uid_from_token = decoded.get("uid")

            # 1b. Fetch the users doc (needed for name, department, PIN check).
            user_ref = db.collection("users").document(email)
            user_doc = await user_ref.get()

            if not user_doc.exists:
                raise HTTPException(status_code=404, detail="User not found")

            user_data = user_doc.to_dict()

            if firebase_uid_from_token:
                # Firebase identity satisfies the verification gate.
                # Stamp it on the user doc so audit logs see a verified-at
                # timestamp consistent with the student PIN flow.
                user_data["pin_verified_at"] = datetime.now(timezone.utc)
            elif not user_data.get("pin_verified_at"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "error_code": "PIN_VERIFICATION_REQUIRED",
                        "message": (
                            "PIN verification required. Provide a valid Firebase ID token "
                            "or complete PIN verification first."
                        ),
                    },
                )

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
                from app.services.security.security_alert_service import SecurityAlertService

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

            # 2.2 Duplicate Device Binding Check (INT-QR-IDENTITY-002)
            # Prevent one device from registering multiple accounts.
            # Same user re-registering is allowed (idempotency).
            existing_users_query = await db.collection("users").where(filter=FieldFilter("device_id", "==", device_id)).get()

            if existing_users_query:
                existing_user = existing_users_query[0].to_dict() or {}
                existing_email = (existing_user.get("email") or "").strip().lower()

                # Allow same user to re-register (idempotent path)
                if existing_email != email.lower():
                    logger.warning(
                        "🚫 Device Already Bound: device_id=%s is registered to %s, attempt by %s",
                        device_id,
                        existing_email,
                        email,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "error_code": "DEVICE_ALREADY_BOUND",
                            "message": (
                                "This device is already registered to another account "
                                f"({existing_email}). Each device can only be bound to one account."
                            ),
                            "bound_to": existing_email,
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
                "last_device_registration_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }

            # 4.5 Stamp the Firebase UID on the profile when we verified one
            # via the faculty-token path; this keeps the canonical profile in
            # sync with `users/{email}.firebase_uid` written below.
            if firebase_uid_from_token:
                update_payload["firebase_uid"] = firebase_uid_from_token

            # 5. Atomically update Firestore (Keyed by Email).
            #    Dual-write window: write to BOTH the canonical collection
            #    (`faculties` / `students`) and the deprecated legacy
            #    collection (`faculty_profiles` / `student_profiles`). This
            #    keeps existing clients that still read the legacy name
            #    working while new clients consume the canonical name. The
            #    legacy write is removed in Phase A6 of the rollout.
            batch = db.batch()
            batch.set(user_ref, update_payload, merge=True)

            canonical_ref = db.collection(canonical_profile).document(email)
            batch.set(canonical_ref, update_payload, merge=True)

            legacy_ref = db.collection(legacy_profile).document(email)
            batch.set(legacy_ref, update_payload, merge=True)

            await batch.commit()

            # 6. Audit Log
            await AuditService.log_action(
                actor_id=email,
                action_type="REGISTRATION_COMPLETED",
                resource="AUTH",
                resource_id=email,
                details={
                    "role": role,
                    "sync": "FIREBASE_AUTH_ACTIVE",
                    "auth_gate": "firebase_token" if firebase_uid_from_token else "pin",
                    "canonical_collection": canonical_profile,
                },
            )

            # 7. Generate Firebase custom token so the app can sign in immediately
            custom_token = None
            app_uid = firebase_uid_from_token
            if not app_uid and auth_sync_success:
                try:
                    app_uid = user.uid
                except UnboundLocalError:
                    app_uid = None
            if app_uid:
                try:
                    raw = auth.create_custom_token(app_uid, developer_claims={"role": role})
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8")
                    custom_token = raw
                except Exception as e:
                    logger.warning("Failed to generate custom token for %s: %s", email, e)

            # 8. Return the freshly written canonical profile so the caller
            # can hand it back to the client. The client uses this as the
            # authoritative source for `is_registered` and never sets the
            # flag locally.
            written_doc = await canonical_ref.get()
            written_profile = written_doc.to_dict() or {}
            result = _strip_sensitive_profile_fields(written_profile)
            if custom_token:
                result["custom_token"] = custom_token
            return result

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

        from app.services.auth.auth_service import AuthService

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
            {"pin_verified_at": datetime.now(timezone.utc)}, merge=True
        )

        profile = await RegistrationService.complete_registration(
            email_input=normalized_email,
            password=reg_data.password or "FIREBASE_IDENTITY_PROTECTED",
            device_info=reg_data.device_info.model_dump(),
            role=reg_data.role,
            firebase_id_token=reg_data.token,
        )

        if profile:
            # Link Firebase UID to Cloud Firestore document
            await db.collection("users").document(normalized_email).update(
                {"firebase_uid": decoded_token.get("uid")}
            )

            return {
                "success": True,
                "message": "Institutional account registered and device bound successfully.",
                "profile": profile,
                "is_registered": True,
            }

        return {"success": False, "message": "Firebase Identity registration failed."}
