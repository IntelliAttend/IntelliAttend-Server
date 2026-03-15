"""
Token Validator - QR Token Validation & Verification
Handles HMAC signature verification and timestamp validation
"""

import base64
import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass

from app.core.config import settings

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """Result of token validation"""

    is_valid: bool
    error_code: str | None = None
    error_message: str | None = None
    details: dict | None = None


@dataclass
class QRComponents:
    """Parsed QR token components"""

    session_id: str
    timestamp: int
    signature: str
    raw_payload: str


class TokenValidator:
    """
    Token validation for Rich IATT Tokens (JSON Payload)
    """

    @staticmethod
    def parse_qr_format(qr_payload: str) -> QRComponents | None:
        """
        Parse IATT token format: IATT::<base64_payload>::<signature>

        QR TOKEN CONTRACT (DO NOT CHANGE):
        IATT::<base64_payload>::<signature>

        Defensive Programming:
        - Sanitizes input (strip whitespace)
        - Validates contract strictly
        - Treats QR token as opaque credential
        """
        try:
            # DEFENSIVE: Sanitize input (remove leading/trailing whitespace)
            # Common issue: QR scanners add \n, \r, or spaces
            qr_payload = qr_payload.strip()

            # Validate IATT prefix (strict contract enforcement)
            if not qr_payload.startswith("IATT::"):
                logger.error("Invalid QR format: Expected 'IATT::' prefix")
                logger.error(
                    "Received (first 20 chars): '%s'",
                    qr_payload[:20] if len(qr_payload) > 20 else qr_payload,
                )
                logger.error("Repr: %s", repr(qr_payload[:30]))
                return None

            # Split parts (Using :: separator to avoid Base64 collisions)
            parts = qr_payload.split("::")
            if len(parts) != 3:
                logger.error("Invalid QR format: Expected 3 parts (using ::), got %d", len(parts))
                logger.error("Expected: IATT::<payload>::<signature>")
                return None

            prefix, payload_b64, signature = parts

            # Decode payload
            try:
                # Add padding if needed
                padding = "=" * (-len(payload_b64) % 4)
                json_str = base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8")
                data = json.loads(json_str)
            except Exception:
                return None

            return QRComponents(
                session_id=data.get("sid", ""),
                timestamp=int(data.get("ts", 0)),
                signature=signature,
                raw_payload=qr_payload,
            )

        except Exception as e:
            logger.error("Error parsing QR format: %s", e)
            return None

    @staticmethod
    def verify_signature(qr_payload: str, secret_key: str = settings.QR_SECRET_KEY) -> bool:
        """
        Verify the signature of the IATT token.
        Format: IATT::<payload>::<signature>
        Signature is HMAC-SHA256(payload) -> truncated 16 chars
        """
        try:
            # DEFENSIVE: Ensure we split using the canonical separator
            parts = qr_payload.strip().split("::")
            if len(parts) != 3:
                return False

            prefix, payload_b64, signature = parts

            # Re-compute signature
            key = secret_key.encode("utf-8")
            message = payload_b64.encode("utf-8")

            computed_bytes = hmac.new(key, message, hashlib.sha256).digest()
            computed_b64 = base64.urlsafe_b64encode(computed_bytes).decode("utf-8")
            computed_signature = computed_b64[:16]

            return hmac.compare_digest(signature, computed_signature)

        except Exception as e:
            logger.error("Signature verification error: %s", e)
            return False

    @staticmethod
    def validate_timestamp(
        token_timestamp: int,
        scan_timestamp: int,
        max_scan_window: int = 7,
        max_network_delay: int = 10,
        max_offline_delay: int = 3600,
        skew_tolerance: int = 2,
        allow_offline: bool = False,
    ) -> ValidationResult:
        """
        Validate token timestamp based on INT-QR-TIME-002:
        - delta_scan = scan_timestamp - issued_at (Must be <= max_scan_window)
        - delta_network = server_received_at - scan_timestamp (Must be <= max_network_delay OR max_offline_delay)
        """
        try:
            # Use server time as source of truth for receipt-time guard
            server_time = int(time.time())

            # 1. Calculate delta_scan (Fairness check)
            delta_scan = scan_timestamp - token_timestamp

            # 2. Calculate delta_network (Security backstop)
            delta_network = server_time - scan_timestamp

            effective_max_delay = max_offline_delay if allow_offline else max_network_delay

            details = {
                "issued_at": token_timestamp,
                "scan_timestamp": scan_timestamp,
                "received_at": server_time,
                "delta_scan": delta_scan,
                "delta_network": delta_network,
                "max_scan_window": max_scan_window,
                "max_network_delay": max_network_delay,
                "max_offline_delay": max_offline_delay,
                "effective_max_delay": effective_max_delay,
                "skew_tolerance": skew_tolerance,
                "offline_mode": allow_offline,
            }

            # --- GUARD 1: Scan-Time Validation (Step 2 in requirement) ---
            # Handle clock skew (scan before issuance - unexpected)
            if delta_scan < -skew_tolerance:
                return ValidationResult(
                    is_valid=False,
                    error_code="TOKEN_FROM_FUTURE",
                    error_message=f"Scan time is before token issuance (delta: {delta_scan}s). Check device clock.",
                    details=details,
                )

            # Handle expiry window
            if delta_scan > max_scan_window:
                return ValidationResult(
                    is_valid=False,
                    error_code="TOKEN_EXPIRED",
                    error_message=f"QR expired. Scanned {delta_scan}s after issuance (max: {max_scan_window}s).",
                    details=details,
                )

            # --- GUARD 2: Receipt-Time Guard (Step 3 in requirement) ---
            if delta_network > effective_max_delay:
                error_code = "OFFLINE_SYNC_EXPIRED" if allow_offline else "SUSPICIOUS_DELAY"
                return ValidationResult(
                    is_valid=False,
                    error_code=error_code,
                    error_message=f"Suspicious network delay ({delta_network}s). Possible replay or connection failure.",
                    details=details,
                )

            return ValidationResult(is_valid=True, details=details)

        except Exception as e:
            return ValidationResult(
                is_valid=False,
                error_code="TIMESTAMP_VALIDATION_ERROR",
                error_message=f"Failed to validate timestamp: {str(e)}",
            )

    @classmethod
    def validate_qr_token(
        cls,
        qr_payload: str,
        scan_timestamp: int,
        secret_key: str = settings.QR_SECRET_KEY,
        max_scan_window: int = settings.QR_TOKEN_EXPIRY_SECONDS,
        max_network_delay: int = settings.QR_MAX_NETWORK_DELAY_SECONDS,
        max_offline_delay: int = settings.QR_MAX_OFFLINE_DELAY_SECONDS,
        skew_tolerance: int = settings.QR_CLOCK_SKEW_TOLERANCE_SECONDS,
        allow_offline: bool = False,
    ) -> ValidationResult:
        """
        Complete QR token validation pipeline
        """
        # Step 1: Parse QR format
        components = cls.parse_qr_format(qr_payload)
        if not components:
            return ValidationResult(
                is_valid=False,
                error_code="INVALID_TOKEN_FORMAT",
                error_message="Invalid QR format. Expected format: IATT::<payload>::<signature>",
            )

        # Step 2: Verify HMAC signature
        if not cls.verify_signature(qr_payload, secret_key):
            return ValidationResult(
                is_valid=False,
                error_code="INVALID_SIGNATURE",
                error_message="QR signature verification failed.",
                details={"session_id": components.session_id},
            )

        # Step 3: Validate timestamp (INT-QR-TIME-002)
        time_validation = cls.validate_timestamp(
            components.timestamp,
            scan_timestamp,
            max_scan_window=max_scan_window,
            max_network_delay=max_network_delay,
            max_offline_delay=max_offline_delay,
            skew_tolerance=skew_tolerance,
            allow_offline=allow_offline,
        )

        if not time_validation.is_valid:
            return time_validation

        # All validations passed
        return ValidationResult(
            is_valid=True,
            details={
                **time_validation.details,
                "session_id": components.session_id,
                "signature_valid": True,
                "decoded_timestamp": components.timestamp,
            },
        )


# Convenience function for quick validation
def validate_token(qr_payload: str, scan_timestamp: int) -> ValidationResult:
    """Quick validation function"""
    return TokenValidator.validate_qr_token(qr_payload, scan_timestamp)
