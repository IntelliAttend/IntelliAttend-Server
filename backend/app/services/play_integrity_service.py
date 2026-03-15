"""
Play Integrity Validation Service
Validates Google Play Integrity tokens with cryptographic nonce binding
"""

import hashlib
import logging
import os
from typing import Any

from googleapiclient.discovery import build
from google.oauth2 import service_account

logger = logging.getLogger(__name__)


class PlayIntegrityService:
    """
    Play Integrity token validation with real Google API integration.
    """

    @staticmethod
    def _get_integrity_service():
        """Initialize the Play Integrity API client"""
        # In GCP environment, this uses Application Default Credentials
        # locally, it uses GOOGLE_APPLICATION_CREDENTIALS env var
        return build("playintegrity", "v1")

    @staticmethod
    async def validate_integrity_token(
        token: str,
        expected_nonce: str,
        student_id: str,
        session_id: str,
        context: str = "regular_class",
    ) -> dict:
        """
        Validate Play Integrity token with Google's servers.
        """
        try:
            package_name = os.getenv("ANDROID_PACKAGE_NAME", "com.intelliattend.app")
            service = PlayIntegrityService._get_integrity_service()

            # Call Google to decode the token
            request_body = {"integrityToken": token}
            response = service.tokens().decode(
                packageName=package_name, body=request_body
            ).execute()

            # Extract verdicts
            token_payload = response.get("tokenPayloadExternal", {})
            device_integrity = token_payload.get("deviceIntegrity", {})
            app_integrity = token_payload.get("appIntegrity", {})
            account_details = token_payload.get("accountDetails", {})
            request_details = token_payload.get("requestDetails", {})

            # 1. Verify Nonce
            actual_nonce = request_details.get("nonce")
            nonce_match = (actual_nonce == expected_nonce)

            # 2. Device Integrity Verdicts
            # MEETS_DEVICE_INTEGRITY: Device has Google Play services and is not modified
            # MEETS_STRONG_INTEGRITY: Hardware-backed integrity
            device_verdict = device_integrity.get("deviceRecognitionVerdict", [])
            has_basic_integrity = "MEETS_DEVICE_INTEGRITY" in device_verdict or "MEETS_STRONG_INTEGRITY" in device_verdict

            # 3. App Integrity
            # Ensure the app matches the official signature
            app_verdict = app_integrity.get("appRecognitionVerdict")
            is_official_app = (app_verdict == "PLAY_RECOGNIZED")

            # 4. Result logic
            valid = nonce_match and has_basic_integrity and is_official_app
            verdict = ", ".join(device_verdict) if device_verdict else "UNKNOWN"

            # Check for rooted devices (heuristically from lack of device integrity)
            is_rooted = "MEETS_DEVICE_INTEGRITY" not in device_verdict

            # Determine if we should block based on policy
            from app.core.config import settings
            
            should_block = not valid
            if settings.ROOTED_DEVICE_POLICY == "ALLOW_ALL":
                should_block = False
            elif settings.ROOTED_DEVICE_POLICY == "CONTEXTUAL":
                # In contextual mode, we might allow non-strong integrity in development
                if settings.ENVIRONMENT == "development":
                    # For development, we only block if nonce is wrong (replay attack)
                    should_block = not nonce_match
                else:
                    # In production contextual, we might be more strict or use trust score
                    should_block = not valid

            result = {
                "valid": valid,
                "verdict": verdict,
                "nonce_match": nonce_match,
                "device_integrity": has_basic_integrity,
                "is_rooted": is_rooted,
                "should_block": should_block,
                "reason": "Validation successful" if valid else "Failed security checks",
            }

            if not nonce_match:
                result["reason"] = "Nonce mismatch - possible replay attack"
            elif not is_official_app:
                result["reason"] = "App not recognized by Play Store"
            elif not has_basic_integrity:
                result["reason"] = f"Device security failure: {verdict}"

            return result

        except Exception as e:
            logger.error("Play Integrity API Error: %s", e)
            # Fail-open or Fail-closed depends on policy
            # For now, we log and return a failure if API fails
            return {
                "valid": False,
                "should_block": True,
                "reason": f"Integrity service error: {str(e)}"
            }


class IntegrityResult:
    """Data class for integrity validation result"""

    def __init__(self, data: dict):
        self.valid = data.get("valid", False)
        self.verdict = data.get("verdict", "UNKNOWN")
        self.nonce_match = data.get("nonce_match", False)
        self.device_integrity = data.get("device_integrity", False)
        self.is_rooted = data.get("is_rooted", False)
        self.should_block = data.get("should_block", False)
        self.reason = data.get("reason", "")
