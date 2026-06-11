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
    """Parsed QR token components (Protocol v5.1)"""

    session_id: str
    room_id: str
    timestamp: int
    version: str
    signature: str
    raw_payload: str


class TokenValidator:
    """
    Token validation for Rich IATT Tokens (JSON Payload)
    """

    @staticmethod
    async def get_session_secret_from_cache(session_id: str) -> dict[str, str] | None:
        """
        Fetch session secret and room_id from Redis cache (Microsecond Fetch).
        Falls back to Firestore if Redis is unavailable or cache miss.
        """
        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                cache_key = f"session_secret:{session_id}"
                data = await redis.get(cache_key)
                if data:
                    return json.loads(data)
        except Exception as e:
            logger.warning(f"Redis secret fetch failed for {session_id}: {e}")

        # Fallback to Firestore (Slow Path)
        try:
            from app.core.firebase import db

            session_ref = db.collection("sessions").document(session_id)
            doc = await session_ref.get()
            if doc.exists:
                data = doc.to_dict()
                return {
                    "secret": data.get("session_secret"),
                    "room_id": data.get("classroom_id") or data.get("room_id"),
                }
        except Exception as e:
            logger.error(f"Firestore fallback failed for {session_id}: {e}")

        return None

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

            # Decode payload. Current SmartBoard contract uses
            # "session_id|timestamp_ms"; older server tokens used JSON.
            try:
                # Add padding if needed
                padding = "=" * (-len(payload_b64) % 4)
                decoded = base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8")
            except Exception:
                return None

            if "|" in decoded:
                session_id, timestamp_raw = decoded.split("|", 1)
                timestamp = int(timestamp_raw)
                if timestamp > 10_000_000_000:
                    timestamp = timestamp // 1000
                data = {"sid": session_id, "rid": "", "ts": timestamp, "v": "6.0"}
            else:
                try:
                    data = json.loads(decoded)
                except Exception:
                    return None

            return QRComponents(
                session_id=data.get("sid", ""),
                room_id=data.get("rid", ""),
                timestamp=int(data.get("ts", 0)),
                version=data.get("v", "5.0"),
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

            # SECURITY FIX (v5.2.1): Strict prefix validation
            # Discovered via stress test S36 — tokens with forged prefixes
            # (e.g. "HACK::") were passing HMAC since only payload was checked.
            if prefix != "IATT":
                logger.warning("SECURITY: Token with invalid prefix '%s' rejected", prefix)
                return False

            # Re-compute signature
            key = secret_key.encode("utf-8")
            message = payload_b64.encode("utf-8")

            computed_digest = hmac.new(key, message, hashlib.sha256).digest()

            # 1. Try full hex match (Native Board v6)
            computed_hex_full = computed_digest.hex()
            if hmac.compare_digest(signature.lower(), computed_hex_full):
                return True

            # 2. Try truncated hex match (legacy v5.2)
            computed_hex = computed_hex_full[:16]
            if hmac.compare_digest(signature.lower(), computed_hex):
                return True

            # 3. Fallback to Base64 match (Mobile App/Legacy)
            computed_b64 = base64.urlsafe_b64encode(computed_digest).decode("utf-8").rstrip("=")[:16]
            return hmac.compare_digest(signature, computed_b64)

        except Exception as e:
            logger.error("Signature verification error: %s", e)
            return False

    @staticmethod
    def validate_timestamp_v5(
        token_timestamp: int,
        scan_timestamp: int,
        server_received_at: int,
        max_scan_window: float = 3.5,  # THE SILVER BULLET: Tight window to kill WhatsApp relay attacks
        max_offline_sync: int = 14400,  # Relaxed sync check (e.g. 4 hours)
        skew_tolerance: float = 0.5,  # Minimal allowance for millisecond-synced CPUs
    ) -> ValidationResult:
        """
        OFFLINE RESILIENCE (v5.1 Protocol)
        1. Presence Check: Were you at the board when it showed the QR? (scan_timestamp vs token_timestamp)
        2. Sync Check: Is this a reasonably recent scan? (server_received_at vs scan_timestamp)
        """
        try:
            # 1. Presence Math (Delta between Board and Phone)
            # Proof of proximity - Student must scan immediately
            delta_scan = scan_timestamp - token_timestamp

            # 2. Sync Math (Delta between Phone and Server)
            # Allowance for poor internet - Upload can be delayed
            delta_network = server_received_at - scan_timestamp

            details = {
                "issued_at": token_timestamp,
                "scanned_at": scan_timestamp,
                "received_at": server_received_at,
                "delta_scan": delta_scan,
                "delta_network": delta_network,
                "max_scan_window": max_scan_window,
                "max_offline_sync": max_offline_sync,
            }

            # A. Presence Check (Abs diff to handle small bi-directional drift)
            if abs(delta_scan) > (max_scan_window + skew_tolerance):
                return ValidationResult(
                    is_valid=False,
                    error_code="STALE_QR_SCAN",
                    error_message=f"QR Presence Check Failed (~{abs(delta_scan)}s). Possible stale photo/spoof.",
                    details=details,
                )

            # B. Sync Check (Network Delay)
            if delta_network > max_offline_sync:
                return ValidationResult(
                    is_valid=False,
                    error_code="SYNC_WINDOW_EXPIRED",
                    error_message="Offline scan sync window expired (max 4h).",
                    details=details,
                )

            return ValidationResult(is_valid=True, details=details)
        except Exception as e:
            return ValidationResult(is_valid=False, error_code="MATH_ERROR", error_message=str(e))

    @classmethod
    def validate_timestamp(
        cls,
        token_timestamp: int,
        scan_timestamp: int,
        server_received_at: int | None = None,
        **kwargs,
    ) -> ValidationResult:
        """Legacy compatibility wrapper for v3 tests"""
        import time

        received_at = server_received_at or int(time.time())
        # Translate old parameters to v5 logic
        max_sync = kwargs.get("max_offline_delay") or kwargs.get("max_network_delay") or 14400
        return cls.validate_timestamp_v5(
            token_timestamp=token_timestamp,
            scan_timestamp=scan_timestamp,
            server_received_at=received_at,
            max_offline_sync=int(max_sync),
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
        ingress_timestamp: float | None = None,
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

        # Step 3: Dual-Timestamp Validation (Offline Resilience v5.1)
        # PERFORMANCE FIX (v5.2.2): Use ingress_timestamp to prevent queue-based rejection
        server_now = int(ingress_timestamp) if ingress_timestamp else int(time.time())
        time_validation = cls.validate_timestamp_v5(
            components.timestamp, scan_timestamp, server_now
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
