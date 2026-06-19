"""
OTP Repository — one-time password verification records.
"""

import hashlib
import secrets
from datetime import datetime, timezone, timedelta
from typing import Any

from sqlalchemy import select, text

from app.core.database import get_session_factory
from app.repositories.base_repository import BaseRepository

OTP_TTL_SECONDS = 300  # 5 minutes


class OTPVerification:
    """Thin wrapper for otp_verifications table operations."""

    def __init__(self):
        self.session_factory = get_session_factory()

    async def generate_and_store(self, user_id: str) -> str:
        """Generate a 6-digit OTP, store its SHA-256 hash, return the plaintext OTP."""
        otp = "".join(str(secrets.randbelow(10)) for _ in range(6))
        otp_hash = hashlib.sha256(otp.encode()).hexdigest()
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=OTP_TTL_SECONDS)

        async with self.session_factory() as session:
            await session.execute(
                text("""INSERT INTO otp_verifications (user_id, otp_hash, expires_at)
                       VALUES (:user_id, :otp_hash, :expires_at)"""),
                {"user_id": user_id, "otp_hash": otp_hash, "expires_at": expires_at},
            )
            await session.commit()

        return otp

    async def verify(self, user_id: str, otp: str) -> bool:
        """Check if any unexpired, unverified OTP matches the given code."""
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
                return False

            # Mark as verified
            await session.execute(
                text("UPDATE otp_verifications SET verified_at = NOW() WHERE id = :id"),
                {"id": row[0]},
            )
            await session.commit()
            return True

    async def clean_expired(self) -> int:
        """Remove expired OTP records. Returns count of removed rows."""
        async with self.session_factory() as session:
            result = await session.execute(
                text("DELETE FROM otp_verifications WHERE expires_at < NOW()")
            )
            await session.commit()
            return result.rowcount
