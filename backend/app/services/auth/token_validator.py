"""
Token Validator - QR Token Validation & Verification
Handles HMAC signature verification and timestamp validation

Supports:
  - v6.x: IATT::<base64_payload>::<hex_signature>  (~86 chars)
  - v7.0: IATT::<Base64URL(20 raw bytes)>           (33 chars)
"""

import base64
import hashlib
import hmac
import json
import logging
import struct
import time
from dataclasses import dataclass

from app.core.config import settings

logger = logging.getLogger(__name__)

# v7.0 binary packing constants
V7_TOKEN_LENGTH = 33
V7_RAW_BYTES = 20
V7_SID_HASH_LEN = 6
V7_TIMESTAMP_LEN = 4
V7_NONCE_LEN = 2
V7_HMAC_LEN = 8
V7_HEADER_LEN = V7_SID_HASH_LEN + V7_TIMESTAMP_LEN + V7_NONCE_LEN  # 12 bytes


@dataclass
class ValidationResult:
    """Result of token validation"""

    is_valid: bool
    error_code: str | None = None
    error_message: str | None = None
    details: dict | None = None


@dataclass
class QRComponents:
    """Parsed QR token components (Protocol v5.1 / v6.x)"""

    session_id: str
    room_id: str
    timestamp: int
    version: str
    signature: str
    raw_payload: str
    nonce: str | None = None


@dataclass
class QRComponentsV7:
    """Parsed QR token components (Protocol v7.0 — binary packed)"""

    session_id_hash: bytes  # 6 bytes — SHA256(sessionId)[:6]
    timestamp_sec: int  # Unix epoch seconds (uint32 BE)
    nonce: bytes  # 2 bytes — random 16-bit value
    hmac_64: bytes  # 8 bytes — truncated HMAC-SHA256
    raw_token: str  # Full token string for logging
    version: str = "7.0"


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
                    return json.loads(data)  # type: ignore[no-any-return]
        except Exception as e:
            logger.warning(f"Redis secret fetch failed for {session_id}: {e}")

        # Fallback to PostgreSQL (Slow Path)
        try:
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.attendance_session import AttendanceSession

            factory = get_session_factory()
            async with factory() as session:
                stmt = select(AttendanceSession).where(AttendanceSession.id == session_id)
                result = await session.execute(stmt)
                att_session = result.scalar_one_or_none()
                if att_session:
                    return {
                        "secret": att_session.qr_secret,
                        "room_id": att_session.room_id,
                    }
        except Exception as e:
            logger.error(f"PostgreSQL fallback failed for {session_id}: {e}")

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

            nonce: str | None = None
            if "|" in decoded:
                # Canonical SmartBoard payload: session_id|timestamp_ms|nonce.
                # Nonce is mandatory under the IntelliAttend QR contract — it's
                # what makes per-token replay distinguishable from a stale
                # second-scan of the same valid QR. HMAC is computed over the
                # full base64 blob, so the nonce is inside the signed envelope.
                parts_decoded = decoded.split("|")
                if len(parts_decoded) < 3 or not parts_decoded[2]:
                    logger.warning(
                        "QR payload missing nonce (got %d parts) — rejecting",
                        len(parts_decoded),
                    )
                    return None
                session_id = parts_decoded[0]
                timestamp = int(parts_decoded[1])
                if timestamp > 10_000_000_000:
                    timestamp = timestamp // 1000
                nonce = parts_decoded[2]
                data = {"sid": session_id, "rid": "", "ts": timestamp, "v": "6.0"}
            else:
                try:
                    data = json.loads(decoded)
                except Exception:
                    return None

            return QRComponents(
                session_id=str(data.get("sid", "")),
                room_id=str(data.get("rid", "")),
                timestamp=int(data.get("ts", 0)),
                version=str(data.get("v", "5.0")),
                signature=signature,
                raw_payload=qr_payload,
                nonce=nonce,
            )

        except Exception as e:
            logger.error("Error parsing QR format: %s", e)
            return None

    @staticmethod
    def detect_format(token: str) -> str:
        """Detect QR token format by length.

        Returns:
            'v7.0' for binary-packed format (33 chars)
            'v6.x' for text-based format (>40 chars)
            'unknown' for anything else
        """
        token = token.strip()
        if not token.startswith("IATT::"):
            return "unknown"
        if len(token) == V7_TOKEN_LENGTH:
            return "v7.0"
        if len(token) > 40:
            return "v6.x"
        return "unknown"

    @staticmethod
    def parse_qr_format_v7(token: str) -> QRComponentsV7 | None:
        """Parse v7.0 binary-packed QR token.

        Format: IATT::<Base64URL(20 raw bytes)>
        Byte layout:
          [0:6]   sessionIdHash  — SHA256(sessionId)[:6]
          [6:10]  timestampSec   — uint32 big-endian Unix epoch seconds
          [10:12] nonce          — 2 random bytes
          [12:20] hmac           — HMAC-SHA256(secret, header)[:8]
        """
        try:
            token = token.strip()
            if not token.startswith("IATT::"):
                return None

            b64_payload = token[6:]  # Strip "IATT::"

            # Restore Base64 padding (board strips '=' to save 1 char)
            padding_needed = (-len(b64_payload)) % 4
            b64_payload += "=" * padding_needed

            raw = base64.urlsafe_b64decode(b64_payload)
            if len(raw) != V7_RAW_BYTES:
                logger.error(
                    "v7.0 token has wrong byte length: expected %d, got %d",
                    V7_RAW_BYTES,
                    len(raw),
                )
                return None

            sid_hash = raw[0:V7_SID_HASH_LEN]
            ts = struct.unpack(">I", raw[V7_SID_HASH_LEN : V7_SID_HASH_LEN + V7_TIMESTAMP_LEN])[0]
            nonce = raw[V7_SID_HASH_LEN + V7_TIMESTAMP_LEN : V7_HEADER_LEN]
            provided_hmac = raw[V7_HEADER_LEN:]

            return QRComponentsV7(
                session_id_hash=sid_hash,
                timestamp_sec=ts,
                nonce=nonce,
                hmac_64=provided_hmac,
                raw_token=token,
            )

        except Exception as e:
            logger.error("Error parsing v7.0 QR format: %s", e)
            return None

    @staticmethod
    def verify_signature_v7(
        token: str,
        full_secret: str,
        components: QRComponentsV7,
    ) -> bool:
        """Verify v7.0 HMAC signature.

        HMAC is computed over the 12-byte header (sid_hash + timestamp + nonce),
        not over the Base64 string. This is a key difference from v6.x.
        """
        try:
            # Reconstruct the 12-byte header
            header = (
                components.session_id_hash
                + struct.pack(">I", components.timestamp_sec)
                + components.nonce
            )

            expected_hmac = hmac.new(
                full_secret.encode("utf-8"),
                header,
                hashlib.sha256,
            ).digest()[:V7_HMAC_LEN]

            return hmac.compare_digest(components.hmac_64, expected_hmac)

        except Exception as e:
            logger.error("v7.0 signature verification error: %s", e)
            return False

    @staticmethod
    def compute_session_id_hash(session_id: str) -> bytes:
        """Compute the 6-byte session ID hash used in v7.0 tokens."""
        return hashlib.sha256(session_id.encode("utf-8")).digest()[:V7_SID_HASH_LEN]

    @staticmethod
    def verify_signature(qr_payload: str, secret_key: str = settings.QR_SECRET_KEY) -> bool:
        """
        Verify the signature of the IATT token (v6.x format).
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
            computed_b64 = (
                base64.urlsafe_b64encode(computed_digest).decode("utf-8").rstrip("=")[:16]
            )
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
                **(time_validation.details or {}),
                "session_id": components.session_id,
                "signature_valid": True,
                "decoded_timestamp": components.timestamp,
            },
        )
