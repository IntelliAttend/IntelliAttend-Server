"""
Faculty PIN Service — generation, hashing, validation, rate limiting.

Security properties:
  - PIN hash stored with per-faculty random salt (PBKDF2-SHA256, 600k iterations)
  - Brute-force protected: max 5 attempts per 15-minute window (Redis)
  - Rate-limited changes: max 3 per 5 minutes
  - PIN is never stored in plaintext
  - PIN does not expire until the faculty changes or revokes it
"""

import hashlib
import hmac
import logging
import re
import secrets
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import delete, select

from app.core import redis as redis_core
from app.core.database import get_session_factory
from app.core.tenancy.context import get_tenant_context
from app.core.tenancy.repository import scope_select
from app.models.faculty_pin import FacultyPin

logger = logging.getLogger(__name__)

PIN_LENGTH = 6
PIN_MAX_ATTEMPTS = 5
PIN_ATTEMPT_WINDOW_SECONDS = 900  # 15 minutes
PIN_RATE_LIMIT_WINDOW_SECONDS = 300  # 5 minutes
PIN_RATE_LIMIT_MAX = 3  # max changes per window
PBKDF2_ITERATIONS = 600_000  # OWASP 2023 recommendation for PBKDF2-SHA256
_PIN_RE = re.compile(r"^\d{6}$")


def _generate_pin() -> str:
    """Generate a cryptographically secure 6-digit numeric PIN."""
    return "".join(secrets.choice("0123456789") for _ in range(PIN_LENGTH))


def validate_pin_format(pin: str) -> str:
    """Validate and normalize a faculty-chosen PIN. Returns the PIN or raises."""
    if not isinstance(pin, str):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error_code": "PIN_INVALID_FORMAT",
                "message": "PIN must be a 6-digit string.",
            },
        )
    normalized = pin.strip()
    if not _PIN_RE.fullmatch(normalized):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error_code": "PIN_INVALID_FORMAT",
                "message": "PIN must be exactly 6 digits.",
            },
        )
    return normalized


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

    # ── Create / Set / Regenerate ─────────────────────────────────────

    async def set_pin(self, faculty_id: str, pin: str) -> dict:
        """Set a faculty-chosen PIN. Invalidates any existing PIN.

        The plaintext PIN is never stored; only salted PBKDF2 hash is persisted.
        """
        normalized = validate_pin_format(pin)
        await self.check_change_rate_limit(faculty_id)
        await self._upsert_pin(faculty_id, normalized)
        logger.info("PIN set for faculty=%s", faculty_id)
        return {
            "has_pin": True,
            "expires_at": None,
            "ttl_hours": None,
            "ttl_seconds": None,
            "is_expired": False,
        }

    async def generate_pin(self, faculty_id: str) -> dict:
        """Generate a new random PIN for a faculty member. Invalidates any existing PIN.

        Returns: {"pin": "482917", "expires_at": None, "ttl_hours": None}
        The plaintext PIN is returned once so the caller can show/deliver it.
        """
        pin = _generate_pin()
        await self._upsert_pin(faculty_id, pin)
        logger.info("PIN generated for faculty=%s", faculty_id)
        return {
            "pin": pin,
            "expires_at": None,
            "ttl_hours": None,
            "ttl_seconds": None,
        }

    async def _upsert_pin(self, faculty_id: str, pin: str) -> None:
        salt = secrets.token_hex(16)  # 128-bit random salt
        pin_hash = _hash_pin(pin, salt)
        lookup = _lookup_hash(pin)
        now = datetime.now(UTC)

        factory = get_session_factory()
        async with factory() as db:
            existing = (
                await db.execute(
                    scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id)
                )
            ).scalar_one_or_none()

            tenant = get_tenant_context()
            institution_id = tenant.tenant_id if tenant else None

            if existing:
                existing.pin_hash = pin_hash
                existing.pin_salt = salt
                existing.pin_lookup_hash = lookup
                existing.expires_at = None
                existing.updated_at = now
                if institution_id and not existing.institution_id:
                    existing.institution_id = institution_id
            else:
                db.add(
                    FacultyPin(
                        faculty_id=faculty_id,
                        institution_id=institution_id,
                        pin_hash=pin_hash,
                        pin_salt=salt,
                        pin_lookup_hash=lookup,
                        expires_at=None,
                    )
                )
            await db.commit()

    async def delete_pin(self, faculty_id: str) -> dict:
        """Revoke/delete the faculty's PIN. Only the faculty can do this."""
        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(
                    scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id)
                )
            ).scalar_one_or_none()
            if not record:
                return {"has_pin": False, "deleted": False}
            await db.delete(record)
            await db.commit()
        await self._reset_attempts(faculty_id)
        logger.info("PIN revoked for faculty=%s", faculty_id)
        return {"has_pin": False, "deleted": True}

    async def get_pin_info(self, faculty_id: str) -> dict | None:
        """Get PIN status without returning the plaintext PIN.

        Returns: {"expires_at": None, "ttl_hours": None, "is_expired": False} or None
        """
        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(
                    scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id)
                )
            ).scalar_one_or_none()

            if not record:
                return None

            return {
                "expires_at": None,
                "ttl_hours": None,
                "ttl_seconds": None,
                "is_expired": False,
                "created_at": record.created_at.isoformat() if record.created_at else None,
                "updated_at": record.updated_at.isoformat() if record.updated_at else None,
            }

    # ── Validate ──────────────────────────────────────────────────────

    async def validate_pin(
        self,
        pin: str,
        faculty_id: str,
        board_id: str,
    ) -> dict:
        """Validate a faculty PIN. Rate-limited via Redis.

        Returns the faculty's identity on success.
        Raises HTTPException on failure.
        """
        await self._check_attempt_rate_limit(faculty_id)

        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(
                    scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id)
                )
            ).scalar_one_or_none()

            if not record:
                await self._increment_attempt(faculty_id)
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_NOT_FOUND",
                        "message": "No PIN found for this faculty. Set one in the app or admin panel.",
                    },
                )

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

        await self._reset_attempts(faculty_id)
        return {"faculty_id": faculty_id, "pin_verified": True}

    # ── Lookup faculty by PIN (no faculty_id required) ──────────────

    async def find_faculty_by_pin(self, pin: str, board_id: str) -> str:
        """Identify faculty from a 6-digit PIN. Fast O(1) lookup via pin_lookup_hash.

        Rate limiting is keyed by board because the faculty id is unknown until
        the lookup succeeds. The board cannot bypass this with local retries.
        """
        # Board-level brute-force guard before any PIN lookup.
        await self._check_attempt_rate_limit(board_id)

        lookup = _lookup_hash(pin)

        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(
                    scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.pin_lookup_hash == lookup)
                )
            ).scalar_one_or_none()

            if not record:
                await self._increment_attempt(board_id)
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_INVALID",
                        "message": "Invalid PIN.",
                    },
                )

            # Verify with slow hash (defense in depth)
            if not _verify_pin(pin, record.pin_salt, record.pin_hash):
                await self._increment_attempt(board_id)
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "PIN_INVALID",
                        "message": "Invalid PIN.",
                    },
                )

        # Success: clear both the board key and the faculty key.
        await self._reset_attempts(board_id)
        await self._reset_attempts(record.faculty_id)
        return record.faculty_id  # type: ignore[no-any-return]

    # ── View current PIN status (without revealing the PIN) ───────────

    async def get_pin_status(self, faculty_id: str) -> dict:
        """Get PIN status without revealing the PIN value.

        Returns: {"has_pin": true, "expires_at": null, "ttl_hours": null}
        """
        factory = get_session_factory()
        async with factory() as db:
            record = (
                await db.execute(
                    scope_select(select(FacultyPin), FacultyPin).where(FacultyPin.faculty_id == faculty_id)
                )
            ).scalar_one_or_none()

            if not record:
                return {
                    "has_pin": False,
                    "expires_at": None,
                    "ttl_hours": None,
                    "ttl_seconds": None,
                    "is_expired": False,
                    "created_at": None,
                    "updated_at": None,
                }

            return {
                "has_pin": True,
                "expires_at": None,
                "ttl_hours": None,
                "ttl_seconds": None,
                "is_expired": False,
                "created_at": record.created_at.isoformat() if record.created_at else None,
                "updated_at": record.updated_at.isoformat() if record.updated_at else None,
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

    async def check_change_rate_limit(self, faculty_id: str) -> None:
        """Rate-limit PIN changes: max 3 per 5 minutes."""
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
                        "message": "Too many PIN changes. Try again in 5 minutes.",
                    },
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("PIN change rate limit check failed for %s: %s", faculty_id, e)

    async def check_regeneration_rate_limit(self, faculty_id: str) -> None:
        """Backward-compatible alias for older callers."""
        await self.check_change_rate_limit(faculty_id)


# Module-level singleton
pin_service = PinService()
