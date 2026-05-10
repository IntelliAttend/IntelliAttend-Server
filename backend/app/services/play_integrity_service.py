"""
Play Integrity Validation Service
Validates Google Play Integrity tokens with cryptographic nonce binding
"""

import asyncio
import logging
import os
from typing import Any

from googleapiclient.discovery import build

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
    ) -> dict[str, Any]:
        """
        Validate Play Integrity token with Google's servers.
        Uses asyncio.to_thread to prevent blocking the event loop.
        """
        try:
            # Check if token is a mock token for development
            if token == "mock_integrity_token":
                return {
                    "valid": True,
                    "verdict": "MEETS_DEVICE_INTEGRITY",
                    "nonce_match": True,
                    "device_integrity": True,
                    "is_rooted": False,
                    "should_block": False,
                    "reason": "MOCK_VALIDATION",
                }

            package_name = os.getenv("ANDROID_PACKAGE_NAME", "com.intelliattend.app")

            # Run blocking API call in a separate thread
            def _call_google():
                service = PlayIntegrityService._get_integrity_service()
                request_body = {"integrityToken": token}
                return (
                    service.tokens().decode(packageName=package_name, body=request_body).execute()
                )

            response = await asyncio.to_thread(_call_google)

            # Extract verdicts
            token_payload = response.get("tokenPayloadExternal", {})
            device_integrity = token_payload.get("deviceIntegrity", {})
            app_integrity = token_payload.get("appIntegrity", {})
            account_details = token_payload.get("accountDetails", {})
            request_details = token_payload.get("requestDetails", {})

            # 1. Verify Nonce
            actual_nonce = request_details.get("nonce")
            nonce_match = actual_nonce == expected_nonce

            # 2. Device Integrity Verdicts
            device_verdict = device_integrity.get("deviceRecognitionVerdict", [])
            has_basic_integrity = (
                "MEETS_DEVICE_INTEGRITY" in device_verdict
                or "MEETS_STRONG_INTEGRITY" in device_verdict
            )

            # 3. App Integrity
            app_verdict = app_integrity.get("appRecognitionVerdict")
            is_official_app = app_verdict == "PLAY_RECOGNIZED"

            # 4. Result logic
            valid = nonce_match and has_basic_integrity and is_official_app
            verdict = ", ".join(device_verdict) if device_verdict else "UNKNOWN"

            # Check for rooted devices
            is_rooted = "MEETS_DEVICE_INTEGRITY" not in device_verdict

            # Determine if we should block based on policy
            from app.core.config import settings

            should_block = not valid
            if settings.ROOTED_DEVICE_POLICY == "ALLOW_ALL":
                should_block = False
            elif settings.ROOTED_DEVICE_POLICY == "CONTEXTUAL":
                if settings.ENVIRONMENT == "development":
                    should_block = not nonce_match
                else:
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
            # FAIL-OPEN Strategy: If API is down or quota hit, we don't block
            # but we flag it for audit trail and trust score penalty.
            #
            # nonce_match MUST be False on error: an attacker who exhausts the
            # API quota could replay captured tokens if we assumed match=True.
            return {
                "valid": False,
                "verdict": "API_ERROR",
                "nonce_match": False,
                "device_integrity": True,  # Fail-open
                "is_rooted": False,
                "should_block": False,
                "attestation_bypassed": True,
                "reason": f"Integrity service error: {str(e)}",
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
