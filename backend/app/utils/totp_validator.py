"""
TOTP Validator for SmartBoard v3.0 Architecture

Supports three formats:
  1. Legacy (epoch-windowed): HMAC-SHA256(secret, epoch) — 64-char hex
  2. Signed Timestamp: "unix_seconds|" + HMAC-SHA256(secret, str(unix_seconds))
  3. Signed Payload: "session_id|timestamp_ms[|nonce]|HMAC" — 3-part QR payload

Auto-detects format: if token contains "|", uses signed timestamp/payload validation.
Otherwise falls back to epoch-windowed (backward compat during migration).
"""

import hashlib
import hmac
import logging
import math
from datetime import UTC, datetime

logger = logging.getLogger(__name__)


class TOTPValidator:

    WINDOW_SIZE_MS = 5000
    MAX_QR_AGE_SECONDS = 15

    @staticmethod
    def derive_full_secret(half1: str, hardware_id: str) -> str:
        """Reconstruct the full session secret from half1 + hardware-bound half2.

        Mirror of ignition_service._derive_full_secret — the board performs
        the same derivation locally so the full secret is never transmitted
        or stored.

        half2 = HMAC-SHA256(hardware_id, half1).hexdigest()[:16]
        full  = half1 + half2
        """
        half2 = hmac.new(
            hardware_id.encode("utf-8"),
            half1.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:16]
        return half1 + half2

    @staticmethod
    def _normalize_secret(secret: str) -> str:
        return secret.replace("-", "").lower()

    @staticmethod
    def _calculate_epoch(timestamp_ms: int) -> int:
        return math.floor(timestamp_ms / TOTPValidator.WINDOW_SIZE_MS)

    @staticmethod
    def generate_token(secret: str, timestamp_ms: int) -> str:
        """Legacy: bare epoch-windowed hash (backward compat for tests)."""
        epoch = TOTPValidator._calculate_epoch(timestamp_ms)
        message = str(epoch).encode("utf-8")
        key = TOTPValidator._normalize_secret(secret).encode("utf-8")
        return hmac.new(key, message, hashlib.sha256).hexdigest()

    @staticmethod
    def generate_signed_token(secret: str, timestamp_s: int | None = None) -> str:
        """Signed timestamp format: 'unix_seconds|HMAC'.

        Args:
            secret: The session_secret.
            timestamp_s: Unix timestamp in seconds. Defaults to now.

        Returns:
            Payload string: "1715318400|a8f5b9c2..."
        """
        if timestamp_s is None:
            timestamp_s = int(datetime.now(UTC).timestamp())
        key = TOTPValidator._normalize_secret(secret).encode("utf-8")
        message = str(timestamp_s).encode("utf-8")
        sig = hmac.new(key, message, hashlib.sha256).hexdigest()
        return f"{timestamp_s}|{sig}"

    @staticmethod
    def validate_token(secret: str, token: str, current_timestamp_ms: int | None = None) -> bool:
        """Auto-detect format and validate.

        If token contains '|' → signed timestamp validation.
        Otherwise → legacy epoch-windowed validation (3-slot sliding window).
        """
        if not secret or not token:
            return False
        if current_timestamp_ms is None:
            current_timestamp_ms = int(datetime.now(UTC).timestamp() * 1000)

        if "|" in token:
            return TOTPValidator._validate_signed_timestamp(
                secret, token, current_timestamp_ms // 1000,
            )

        return TOTPValidator._validate_epoch_window(
            secret, token, current_timestamp_ms,
        )

    @staticmethod
    def _validate_signed_timestamp(secret: str, token: str, server_time_s: int) -> bool:
        """Signed payload validation: HMAC check + 15s age window.

        Supports two inner formats:
          - Legacy:     "unix_seconds|HMAC"
          - SmartBoard: "session_id|timestamp_ms[|nonce]|HMAC"

        Uses rsplit to isolate the signature from the variable-length content.
        Gate 1 of the Trust Engine. Pure CPU math — no I/O.
        """
        parts = token.rsplit("|", 1)
        if len(parts) != 2:
            return False

        content, provided_hash = parts

        if "|" in content:
            # SmartBoard 3-part payload: session_id|timestamp_ms[|nonce]
            content_parts = content.split("|")
            try:
                qr_timestamp = int(content_parts[1])
            except (IndexError, ValueError):
                return False
        else:
            # Legacy signed timestamp: unix_seconds
            try:
                qr_timestamp = int(content)
            except ValueError:
                return False

        age = abs(server_time_s - (qr_timestamp // 1000 if qr_timestamp > 10_000_000_000 else qr_timestamp))
        if age > TOTPValidator.MAX_QR_AGE_SECONDS:
            return False

        key = TOTPValidator._normalize_secret(secret).encode("utf-8")
        message = content.encode("utf-8")
        expected_full = hmac.new(key, message, hashlib.sha256).hexdigest()
        expected_truncated = expected_full[:16]

        if hmac.compare_digest(expected_truncated, provided_hash):
            return True
        return len(provided_hash) > 16 and hmac.compare_digest(expected_full, provided_hash)

    @staticmethod
    def _validate_epoch_window(secret: str, token: str, current_timestamp_ms: int) -> bool:
        """Legacy epoch-windowed validation: 3-slot sliding window (backward compat)."""
        normalized_secret = TOTPValidator._normalize_secret(secret)
        current_epoch = TOTPValidator._calculate_epoch(current_timestamp_ms)

        for offset in [-1, 0, 1]:
            epoch = current_epoch + offset
            message = str(epoch).encode("utf-8")
            key = normalized_secret.encode("utf-8")
            expected = hmac.new(key, message, hashlib.sha256).hexdigest()
            if hmac.compare_digest(expected, token):
                return True

        return False
