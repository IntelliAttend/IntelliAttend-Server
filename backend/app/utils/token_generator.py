"""
DEPRECATED — Token Generator for Legacy IATT QR Codes.

Superseded by TOTPValidator with signed timestamp payloads.
Preserved only for backward compatibility with SmartBoards running
pre-TOTP firmware (IATT::<b64>::<sig> format).

SmartBoard v3.0+ generates signed timestamp payloads:
  "{unix_seconds}|{HMAC-SHA256(session_secret, unix_seconds)}"

GOLDEN CONTRACT (DO NOT CHANGE — legacy compat only):
  Format: IATT::<base64_payload>::<hmac_signature>
  Payload: session_id|timestamp_ms
  Base64: standard base64 (RFC 4648, with padding)
  Signature: HMAC-SHA256(session_secret, base64_payload) → full 64-char hex digest
  Validation: uses session_secret (per-session unique key)
"""

import base64
import hashlib
import hmac
import warnings
from datetime import UTC, datetime

from app.core.config import settings


class TokenGenerator:
    """DEPRECATED — Use TOTPValidator for new code."""
    """
    Generates and validates secure QR tokens aligned with SmartBoard TotpEngine.

    Both parties MUST use the same:
    - base64 encoding (standard, with padding)
    - signing key (session_secret)
    - signature length (full 64-char hex)
    """

    QR_TOKEN_PREFIX = "IATT"
    TOKEN_VALIDITY_SECONDS = settings.QR_TOKEN_EXPIRY_SECONDS
    GRACE_PERIOD_SECONDS = 2  # Additional buffer for clock sync issues

    @staticmethod
    def generate_token(
        session_id: str,
        session_secret: str,
        class_id: str = "UNKNOWN",
        room_id: str = "UNKNOWN",
        subject_id: str = "UNKNOWN",
        sequence: int = 0,
    ) -> dict[str, any]:
        """DEPRECATED - Use TOTPValidator.generate_signed_token()."""
        warnings.warn(
            "TokenGenerator is deprecated. Use TOTPValidator.generate_signed_token().",
            DeprecationWarning,
            stacklevel=2,
        )
        import secrets

        timestamp_ms = int(datetime.now(UTC).timestamp() * 1000)
        expiry_ms = timestamp_ms + (TokenGenerator.TOKEN_VALIDITY_SECONDS * 1000)

        # 1. Construct payload: session_id|timestamp_ms|nonce. Nonce is
        # mandatory under the QR contract — see token_validator.parse_qr_format.
        nonce = secrets.token_urlsafe(4)
        payload_str = f"{session_id}|{timestamp_ms}|{nonce}"

        # 2. Standard base64 (with padding) — matches SmartBoard TotpEngine
        payload_b64 = base64.b64encode(payload_str.encode("utf-8")).decode("utf-8")

        # 3. HMAC-SHA256 using session_secret — full 64-char hex digest
        signature = TokenGenerator._generate_signature(payload_b64, session_secret)

        # 4. Final token: IATT::<payload>::<signature>
        token = f"{TokenGenerator.QR_TOKEN_PREFIX}::{payload_b64}::{signature}"

        return {
            "token": token,
            "timestamp": timestamp_ms // 1000,
            "expiry": expiry_ms // 1000,
            "timestamp_ms": timestamp_ms,
            "expiry_ms": expiry_ms,
            "sequence": sequence,
            "session_id": session_id,
            "payload": {
                "sid": session_id,
                "ts": timestamp_ms // 1000,
                "seq": sequence,
                "cid": class_id,
                "rid": room_id,
                "sub": subject_id,
                "session_id": session_id,
                "timestamp_ms": timestamp_ms,
                "class_id": class_id,
                "room_id": room_id,
                "subject_id": subject_id,
            },
        }

    @staticmethod
    def _generate_signature(payload_b64: str, secret: str) -> str:
        """Generate full HMAC-SHA256 hex signature (64 chars)."""
        key = secret.encode("utf-8")
        return hmac.new(key, payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def validate_token(
        token: str,
        session_secret: str,
        current_timestamp_ms: int | None = None,
    ) -> tuple[bool, dict | None, str | None]:
        """DEPRECATED - Use TOTPValidator.validate_token() for new code.

        Args:
            token: Full QR token string (IATT::<b64>::<sig>)
            session_secret: Per-session HMAC signing key
            current_timestamp_ms: OPTIONAL - Edge-Timestamping. Pass the exact
                millisecond the server *received* the network packet (captured
                by the `add_ingress_timestamp` middleware in main.py before any
                queue/handler lag). If omitted, falls back to `datetime.now()`
                which can include several hundred ms of FastAPI/Uvicorn queue
                latency under load and unfairly penalize students.

        Returns:
            (is_valid, payload_dict, error_message)
        """
        warnings.warn(
            "TokenGenerator is deprecated. Use TOTPValidator.validate_token().",
            DeprecationWarning,
            stacklevel=2,
        )
        try:
            # Parse token format: IATT::<payload>::<signature>
            parts = token.strip().split("::")
            if len(parts) != 3:
                return False, None, "Invalid token format. Expected IATT::<payload>::<signature>"

            prefix, payload_b64, signature = parts

            if prefix != TokenGenerator.QR_TOKEN_PREFIX:
                return False, None, "Invalid token prefix"

            # Verify HMAC-SHA256 signature using session_secret
            computed_signature = TokenGenerator._generate_signature(payload_b64, session_secret)

            if not hmac.compare_digest(signature.lower(), computed_signature.lower()):
                return False, None, "Invalid signature — token may be tampered"

            # Decode payload: session_id|timestamp_ms
            payload_str = base64.b64decode(payload_b64).decode("utf-8")

            if "|" not in payload_str:
                return False, None, "Invalid payload format"

            parts = payload_str.split("|")
            session_id = parts[0]
            timestamp_ms = int(parts[1])

            # Timestamp validation: Protocol v6.1 Edge-Timestamped Drift Check.
            # If the caller passed `current_timestamp_ms` (from the middleware-
            # captured ingress time), we use that instead of `now()` so server
            # queue latency does not eat into the student's drift budget.
            if current_timestamp_ms is None:
                current_timestamp_ms = int(datetime.now(UTC).timestamp() * 1000)
            drift_ms = abs(current_timestamp_ms - timestamp_ms)

            max_drift_ms = settings.QR_CLOCK_SKEW_TOLERANCE_SECONDS * 1000  # Configurable window: QR lifecycle + human reaction + GPS warmup + network transit

            if drift_ms > max_drift_ms:
                return False, None, f"Token expired or clock out of sync (Drift: {drift_ms/1000:.1f}s, Max: 12.0s)"

            payload_data = {
                "sid": session_id,
                "ts": timestamp_ms // 1000,
                "seq": 0,
                "cid": "UNKNOWN",
                "rid": "UNKNOWN",
                "sub": "UNKNOWN",
                "session_id": session_id,
                "timestamp_ms": timestamp_ms,
            }
            return True, payload_data, None

        except Exception as e:
            return False, None, f"Token validation error: {str(e)}"

    @staticmethod
    def extract_session_id(token: str) -> str | None:
        """
        Extract session ID from token without full validation.
        Useful for quick lookups before full validation.
        """
        try:
            parts = token.strip().split("::")
            if len(parts) != 3:
                return None

            payload_b64 = parts[1]
            payload_str = base64.b64decode(payload_b64).decode("utf-8")

            if "|" not in payload_str:
                return None

            session_id, _ = payload_str.split("|", 1)
            return session_id

        except Exception:
            return None
