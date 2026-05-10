"""
TOTP Validator for SmartBoard v3.0 Architecture

Supports two formats:
  1. Legacy (epoch-windowed): HMAC-SHA256(secret, epoch) — 64-char hex
  2. Signed Timestamp: "unix_seconds|" + HMAC-SHA256(secret, str(unix_seconds))

Auto-detects format: if token contains "|", uses signed timestamp validation.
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
        """Signed timestamp validation: HMAC check + 15s age window.

        Gate 1 of the Trust Engine. Pure CPU math — no I/O.
        """
        parts = token.split("|", 1)
        if len(parts) != 2:
            return False

        raw_ts, provided_hash = parts
        try:
            qr_timestamp = int(raw_ts)
        except ValueError:
            return False

        age = abs(server_time_s - qr_timestamp)
        if age > TOTPValidator.MAX_QR_AGE_SECONDS:
            return False

        key = TOTPValidator._normalize_secret(secret).encode("utf-8")
        message = raw_ts.encode("utf-8")
        expected = hmac.new(key, message, hashlib.sha256).hexdigest()

        return hmac.compare_digest(expected, provided_hash)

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
