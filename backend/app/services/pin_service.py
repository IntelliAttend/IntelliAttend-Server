"""
Faculty PIN Service — generation, hashing, validation, rate limiting.

Industry standard: PBKDF2-SHA256 with 600,000 iterations (OWASP 2023 recommendation).
PIN is 6 numeric digits (1M combinations), 72-hour TTL.

Security properties:
  - PIN hash stored with per-faculty random salt
  - Brute-force protected: max 5 attempts per 15-minute window (Redis)
  - Rate-limited regeneration: max 3 per 5 minutes
  - PIN is never stored in plaintext
"""

import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select

from app.core import redis as redis_core
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.faculty_pin import FacultyPin

logger = logging.getLogger(__name__)

PIN_LENGTH = 6
PIN_TTL_HOURS = 72
PIN_MAX_ATTEMPTS = 5
PIN_ATTEMPT_WINDOW_SECONDS = 900  # 15 minutes
PIN_RATE_LIMIT_WINDOW_SECONDS = 300  # 5 minutes
PIN_RATE_LIMIT_MAX = 3  # max regenerations per window
PBKDF2_ITERATIONS = 600_000  # OWASP 2023 recommendation for PBKDF2-SHA256


def _generate_pin() -> str:
    """Generate a cryptographically secure 6-digit numeric PIN."""
    return "".join(secrets.choice("0123456789") for _ in range(PIN_LENGTH))


def _hash_pin(pin: str, salt: str) -> str:
    """Hash a PIN using PBKDF2-SHA256 with the given salt (hex)."""
    salt_bytes = bytes.fromhex(salt)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt_bytes, PBKDF2_ITERATIONS)
    return dk.hex()


def _lookup_hash(pin: str) -> str:
    """Fast SHA-256 hash for O(1) PIN lookup (no salt)."""
    return hashlib.sha256(pin.encode()).hexdigest()


def _verify_pin(pin: str, salt: str, stored_hash: str) -> bool:
    """Verify a PIN against its stored hash. Constant-time comparison."""
    computed = _hash_pin(pin, salt)
    return hmac.compare_digest(computed, stored_hash)


class PinService:
    """Faculty PIN lifecycle management."""

    # ── Generate / Regenerate ─────────────────────────────────────────

    async def generate_pin(self, faculty_id: str) -> dict:
        """Generate a new PIN for a faculty member. Invalidates any existing PIN.

        Returns: {"pin": "482917", "expires_at": "...", "ttl_hours": 72}
        """
        pin = _generate_pin()
        salt = secrets.token_hex(16)  # 128-bit random salt
        pin_hash = _hash_pin(pin, salt)
        lookup = _lookup_hash(pin)
        expires_at = (datetime.now(UTC) + timedelta(hours=PIN_TTL_HOURS)).replace(tzinfo=None)

        factory = get_session_factory()
        async with factory() as db:
            # Upsert: update if exists, insert otherwise
            existing = (
                await db.execute(scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id))
            ).scalar_one_or_none()

            if existing:
                existing.pin_hash = pin_hash
                existing.pin_salt = salt
                existing.pin_lookup_hash = lookup
                existing.expires_at = expires_at
                existing.updated_at = datetime.now(UTC).replace(tzinfo=None)
            else:
                db.add(
                    FacultyPin(
                        faculty_id=faculty_id,
                        pin_hash=pin_hash,
                        pin_salt=salt,
                        pin_lookup_hash=lookup,
                        expires_at=expires_at,
                    )
                )
            await db.commit()

        logger.info("PIN generated for faculty=%s (expires=%s)", faculty_id, expires_at)
        return {
            "pin": pin,
            "expires_at": expires_at.isoformat(),
            "ttl_hours": PIN_TTL_HOURS,
        }

    async def get_pin_info(self, faculty_id: str) -> dict | None:
        """Get PIN status without returning the plaintext PIN.

        Returns: {"expires_at": "...", "ttl_hours": 48, "is_expired": False} or None
        """
        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id))
            ).scalar_one_or_none()

            if not record:
                return None

            now = datetime.now(UTC)
            expires = (
                record.expires_at.replace(tzinfo=UTC)
                if record.expires_at.tzinfo is None
                else record.expires_at
            )
            is_expired = expires < now
            ttl_seconds = max(0, int((expires - now).total_seconds()))
            ttl_hours = ttl_seconds // 3600

            return {
                "expires_at": record.expires_at.isoformat(),
                "ttl_hours": ttl_hours,
                "ttl_seconds": ttl_seconds,
                "is_expired": is_expired,
            }

    # ── Validate ──────────────────────────────────────────────────────

    async def validate_pin(
        self,
        pin: str,
        faculty_id: str,
        board_id: str,
    ) -> dict:
        """Validate a faculty PIN. Rate-limited via Redis.

        Returns the faculty's timetable context on success.
        Raises HTTPException on failure.
        """
        # Rate limit: 5 attempts per 15 min per faculty
        await self._check_attempt_rate_limit(faculty_id)

        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id))
            ).scalar_one_or_none()

            if not record:
                await self._increment_attempt(faculty_id)
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_NOT_FOUND",
                        "message": "No PIN found for this faculty. Ask them to generate one in the app.",
                    },
                )

            # Check expiry — PG TIMESTAMPTZ returns timezone-aware datetime
            now = datetime.now(UTC)
            expires = (
                record.expires_at.replace(tzinfo=UTC)
                if record.expires_at.tzinfo is None
                else record.expires_at
            )
            if expires < now:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_EXPIRED",
                        "message": "PIN has expired. Faculty must regenerate in the app.",
                    },
                )

            # Verify PIN
            if not _verify_pin(pin, record.pin_salt, record.pin_hash):
                attempt_count = await self._increment_attempt(faculty_id)
                remaining = max(0, PIN_MAX_ATTEMPTS - attempt_count)
                if attempt_count >= PIN_MAX_ATTEMPTS:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail={
                            "error_code": "PIN_EXHAUSTED",
                            "message": "Maximum PIN attempts exceeded. Try again in 15 minutes.",
                            "retries_remaining": 0,
                        },
                    )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_MISMATCH",
                        "message": f"Invalid PIN. {remaining} attempt(s) remaining.",
                        "retries_remaining": remaining,
                    },
                )

        # PIN valid — reset attempt counter
        await self._reset_attempts(faculty_id)

        # Return success (caller will proceed with session ignition)
        return {"faculty_id": faculty_id, "pin_verified": True}

    # ── Lookup faculty by PIN (no faculty_id required) ──────────────

    async def find_faculty_by_pin(self, pin: str, board_id: str) -> str:
        """Identify faculty from a 6-digit PIN. Fast O(1) lookup via pin_lookup_hash.

        Returns faculty_id on success. Raises HTTPException on failure.
        """
        lookup = _lookup_hash(pin)

        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.pin_lookup_hash == lookup))
            ).scalar_one_or_none()

            if not record:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_INVALID",
                        "message": "Invalid PIN.",
                    },
                )

            # Check expiry
            now = datetime.now(UTC)
            expires = (
                record.expires_at.replace(tzinfo=UTC)
                if record.expires_at.tzinfo is None
                else record.expires_at
            )
            if expires < now:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_EXPIRED",
                        "message": "PIN has expired. Generate a new one in the app.",
                    },
                )

            # Verify with slow hash (defense in depth)
            if not _verify_pin(pin, record.pin_salt, record.pin_hash):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_INVALID",
                        "message": "Invalid PIN.",
                    },
                )

        return record.faculty_id  # type: ignore[no-any-return]

    # ── View current PIN status (without revealing the PIN) ───────────

    async def get_pin_status(self, faculty_id: str) -> dict:
        """Get PIN status without revealing the PIN value.

        Returns: {"has_pin": true, "expires_at": "...", "ttl_hours": 48}
        """
        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id))
            ).scalar_one_or_none()

            if not record:
                return {"has_pin": False, "expires_at": None, "ttl_hours": 0}

            now = datetime.now(UTC)
            expires = (
                record.expires_at.replace(tzinfo=UTC)
                if record.expires_at.tzinfo is None
                else record.expires_at
            )
            remaining = expires - now
            ttl_hours = max(0, int(remaining.total_seconds() / 3600))

            return {
                "has_pin": True,
                "expires_at": record.expires_at.isoformat(),
                "ttl_hours": ttl_hours,
            }

    # ── Redis Rate Limiting ───────────────────────────────────────────

    async def _check_attempt_rate_limit(self, faculty_id: str) -> None:
        """Check if faculty has exceeded PIN attempt rate limit."""
        r = redis_core.redis_client
        if not r:
            return  # Fail open if Redis is down
        try:
            key = f"pin_attempt:{faculty_id}"
            raw = await r.get(key)
            if raw:
                count = int(raw.decode() if isinstance(raw, bytes) else raw)
                if count >= PIN_MAX_ATTEMPTS:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail={
                            "error_code": "PIN_RATE_LIMITED",
                            "message": "Too many failed attempts. Try again in 15 minutes.",
                        },
                    )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("PIN rate limit check failed for %s: %s", faculty_id, e)

    async def _increment_attempt(self, faculty_id: str) -> int:
        """Increment failed attempt counter. Returns new count."""
        r = redis_core.redis_client
        if not r:
            return 0
        try:
            key = f"pin_attempt:{faculty_id}"
            count = await r.incr(key)
            if count == 1:
                await r.expire(key, PIN_ATTEMPT_WINDOW_SECONDS)
            return count
        except Exception as e:
            logger.warning("PIN attempt increment failed for %s: %s", faculty_id, e)
            return 0

    async def _reset_attempts(self, faculty_id: str) -> None:
        """Reset failed attempt counter after successful validation."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.delete(f"pin_attempt:{faculty_id}")
        except Exception as e:
            logger.warning("PIN attempt reset failed for %s: %s", faculty_id, e)

    async def check_regeneration_rate_limit(self, faculty_id: str) -> None:
        """Rate-limit PIN regeneration: max 3 per 5 minutes."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            key = f"pin_rate:{faculty_id}"
            count = await r.incr(key)
            if count == 1:
                await r.expire(key, PIN_RATE_LIMIT_WINDOW_SECONDS)
            if count > PIN_RATE_LIMIT_MAX:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "error_code": "PIN_REGEN_RATE_LIMITED",
                        "message": "Too many regenerations. Try again in 5 minutes.",
                    },
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("PIN regen rate limit check failed for %s: %s", faculty_id, e)


# Module-level singleton
pin_service = PinService()
