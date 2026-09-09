"""
OTP Repository — one-time password verification records.
"""

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text

from app.core import redis as redis_core
from app.core.database import get_session_factory
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)

OTP_TTL_SECONDS = 300  # 5 minutes
OTP_MAX_ATTEMPTS = 5  # lockout after 5 failed attempts
ATTEMPT_KEY_PREFIX = "otp_attempts:"


class OTPVerification:
    """Thin wrapper for otp_verifications table operations."""

    def __init__(self):
        self.session_factory = get_session_factory()

    async def _get_attempt_count(self, user_id: str) -> int:
        """Check Redis for failed OTP attempt count."""
        if not redis_core.redis_client:
            return 0
        try:
            val = await redis_core.redis_client.get(f"{ATTEMPT_KEY_PREFIX}{user_id}")
            return int(val) if val else 0
        except Exception:
            return 0

    async def _increment_attempts(self, user_id: str) -> int:
        """Increment failed attempt counter in Redis with OTP-window TTL."""
        if not redis_core.redis_client:
            return 1
        try:
            key = f"{ATTEMPT_KEY_PREFIX}{user_id}"
            count = await redis_core.redis_client.incr(key)
            if count == 1:
                await redis_core.redis_client.expire(key, OTP_TTL_SECONDS)
            return count  # type: ignore[no-any-return]
        except Exception:
            return 1

    async def _clear_attempts(self, user_id: str) -> None:
        """Remove failed attempt counter on successful verification."""
        if not redis_core.redis_client:
            return
        try:
            await redis_core.redis_client.delete(f"{ATTEMPT_KEY_PREFIX}{user_id}")
        except Exception as e:
            logger.warning("Failed to clear OTP attempt counter for %s: %s", user_id, e)

    async def generate_and_store(self, user_id: str) -> str:
        """Generate a 6-digit OTP, store its SHA-256 hash, return the plaintext OTP."""
        otp = "".join(str(secrets.randbelow(10)) for _ in range(6))
        otp_hash = hashlib.sha256(otp.encode()).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(seconds=OTP_TTL_SECONDS)

        async with self.session_factory() as session:
            await session.execute(
                text("""INSERT INTO otp_verifications (user_id, otp_hash, expires_at)
                       VALUES (:user_id, :otp_hash, :expires_at)"""),
                {"user_id": user_id, "otp_hash": otp_hash, "expires_at": expires_at},
            )
            await session.commit()

        return otp

    async def verify(self, user_id: str, otp: str, consume: bool = True) -> bool:
        """Check if any unexpired, unverified OTP matches the given code.

        Includes rate-limit: blocks after OTP_MAX_ATTEMPTS failures within the
        OTP validity window. Attempt counter is stored in Redis and resets on
        successful verification or OTP expiry.

        When consume=True (default), marks the OTP as verified (consumed).
        When consume=False, validates without consuming — useful for pre-check
        before password entry.
        """
        # Check attempt lockout before verifying
        attempts = await self._get_attempt_count(user_id)
        if attempts >= OTP_MAX_ATTEMPTS:
            return False

        otp_hash = hashlib.sha256(otp.encode()).hexdigest()

        async with self.session_factory() as session:
            result = await session.execute(
                text("""SELECT id FROM otp_verifications
                       WHERE user_id = :user_id
                       AND otp_hash = :otp_hash
                       AND expires_at > NOW()
                       AND verified_at IS NULL
                       ORDER BY created_at DESC
                       LIMIT 1"""),
                {"user_id": user_id, "otp_hash": otp_hash},
            )
            row = result.fetchone()
            if not row:
                await self._increment_attempts(user_id)
                return False

            if consume:
                # Mark as verified (consumed)
                await session.execute(
                    text("UPDATE otp_verifications SET verified_at = NOW() WHERE id = :id"),
                    {"id": row[0]},
                )
                await session.commit()

        # Clear attempt counter on success
        await self._clear_attempts(user_id)
        return True

    async def clean_expired(self) -> int:
        """Remove expired OTP records. Returns count of removed rows."""
        async with self.session_factory() as session:
            result = await session.execute(
                text("DELETE FROM otp_verifications WHERE expires_at < NOW()")
            )
            await session.commit()
            return result.rowcount  # type: ignore[no-any-return]
