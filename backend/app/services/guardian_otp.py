"""Guardian phone OTP — WhatsApp verification for admission guardians.

Reuses the existing OpenWA gateway individual-chat delivery (the same path
faculty SmartBoard PINs take). Codes are salted SHA-256 hashes, expire in
10 minutes, allow 5 attempts, enforce a 30s resend cooldown and a
5-per-hour cap per number. Verification is optional in the admission flow:
once verified, the phone field locks in the UI and the verified stamp is
consumed onto the admission at create/update time.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.phone_otp import PhoneOtpChallenge
from app.services.whatsapp_service import _mask_phone, normalize_number, phone_to_jid, send_text

logger = logging.getLogger(__name__)

PURPOSE = "guardian_phone"
CODE_TTL = timedelta(minutes=10)
RESEND_COOLDOWN = timedelta(seconds=30)
HOURLY_CAP = 5
MAX_ATTEMPTS = 5
VERIFIED_CONSUME_WINDOW = timedelta(minutes=30)


class OtpError(Exception):
    """User-correctable OTP failure (bad code, expired, cooldown...)."""


class OtpDeliveryError(OtpError):
    """The code could not be delivered (gateway unconfigured/down)."""


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _hash(salt: str, code: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


async def _latest(
    session: AsyncSession, phone: str, *, unconsumed_only: bool = False
) -> PhoneOtpChallenge | None:
    stmt = scope_select(
        select(PhoneOtpChallenge).where(
            PhoneOtpChallenge.phone == phone,
            PhoneOtpChallenge.purpose == PURPOSE,
        ),
        PhoneOtpChallenge,
    )
    if unconsumed_only:
        stmt = stmt.where(PhoneOtpChallenge.consumed_at.is_(None))
    stmt = stmt.order_by(PhoneOtpChallenge.created_at.desc()).limit(1)
    return (await session.execute(stmt)).scalar_one_or_none()


class GuardianOtpService:
    """Stateless helpers over phone_otp_challenges."""

    @staticmethod
    async def send_guardian_otp(session: AsyncSession, *, phone: str) -> dict[str, Any]:
        normalized = normalize_number(phone)
        if not normalized:
            raise OtpError("Enter a valid phone number")

        now = datetime.now(UTC)
        latest = await _latest(session, normalized)
        if latest is not None:
            created = _aware(latest.created_at)
            if created is not None and now - created < RESEND_COOLDOWN:
                remaining = int((RESEND_COOLDOWN - (now - created)).total_seconds()) + 1
                raise OtpError(f"Please wait {remaining}s before requesting another code")

        recent_count = int(
            (
                await session.execute(
                    scope_select(
                        select(func.count())
                        .select_from(PhoneOtpChallenge)
                        .where(
                            PhoneOtpChallenge.phone == normalized,
                            PhoneOtpChallenge.purpose == PURPOSE,
                            PhoneOtpChallenge.created_at > now - timedelta(hours=1),
                        ),
                        PhoneOtpChallenge,
                    )
                )
            ).scalar()
            or 0
        )
        if recent_count >= HOURLY_CAP:
            raise OtpError("Too many codes requested for this number. Try again later.")

        deliverable = bool(settings.OPENWA_ENABLED and settings.GUARDIAN_OTP_WHATSAPP_ENABLED)
        if not deliverable and not settings.OTP_DEV_ECHO:
            raise OtpDeliveryError(
                "WhatsApp OTP is not configured on this server yet. "
                "You can continue without verification."
            )

        code = f"{secrets.randbelow(1_000_000):06d}"
        salt = uuid4().hex[:16]
        row = PhoneOtpChallenge(
            purpose=PURPOSE,
            phone=normalized,
            code_hash=_hash(salt, code),
            salt=salt,
            expires_at=now + CODE_TTL,
        )
        stamp_instance(row)
        session.add(row)
        await session.flush()

        if deliverable:
            jid = phone_to_jid(normalized)
            message = (
                f"IntelliAttend: your verification code is {code}. "
                "It expires in 10 minutes. Do not share it."
            )
            result = await send_text(jid, message) if jid else None
            if result is None:
                await session.delete(row)
                await session.flush()
                raise OtpDeliveryError(
                    "Could not send the WhatsApp code. Check the number and try again."
                )

        logger.info("guardian OTP issued for %s", _mask_phone(normalized))
        if settings.OTP_DEV_ECHO:
            # Local/dev demo only: surface the code in logs so the flow can be
            # proven without a real WhatsApp number. Never in production.
            logger.info("DEV guardian OTP for %s: %s", _mask_phone(normalized), code)
        return {
            "sent": True,
            "masked_phone": _mask_phone(normalized),
            "expires_in_seconds": int(CODE_TTL.total_seconds()),
            "dev_code": code if settings.OTP_DEV_ECHO else None,
        }

    @staticmethod
    async def verify_guardian_otp(
        session: AsyncSession, *, phone: str, code: str
    ) -> dict[str, Any]:
        normalized = normalize_number(phone)
        if not normalized:
            raise OtpError("Enter a valid phone number")

        row = await _latest(session, normalized, unconsumed_only=True)
        if row is None:
            raise OtpError("No verification code was requested for this number")
        if row.verified_at is not None:
            return {"verified": True, "verified_at": _aware(row.verified_at).isoformat()}

        now = datetime.now(UTC)
        expires = _aware(row.expires_at)
        if expires is not None and now > expires:
            raise OtpError("This code has expired. Request a new one.")
        if row.attempts >= MAX_ATTEMPTS:
            raise OtpError("Too many incorrect attempts. Request a new code.")

        if not hmac.compare_digest(_hash(row.salt, code.strip()), row.code_hash):
            row.attempts += 1
            await session.flush()
            remaining = MAX_ATTEMPTS - row.attempts
            raise OtpError(f"Incorrect code ({remaining} attempt(s) left)")

        row.verified_at = now
        await session.flush()
        logger.info("guardian phone verified %s", _mask_phone(normalized))
        return {"verified": True, "verified_at": now.isoformat()}

    @staticmethod
    async def has_verified_phone(session: AsyncSession, *, phone: str) -> bool:
        """Non-consuming peek: a verified, unconsumed challenge exists in-window."""
        normalized = normalize_number(phone)
        if not normalized:
            return False
        stmt = scope_select(
            select(PhoneOtpChallenge).where(
                PhoneOtpChallenge.phone == normalized,
                PhoneOtpChallenge.purpose == PURPOSE,
                PhoneOtpChallenge.verified_at.is_not(None),
                PhoneOtpChallenge.consumed_at.is_(None),
            ),
            PhoneOtpChallenge,
        ).order_by(PhoneOtpChallenge.verified_at.desc()).limit(1)
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return False
        verified_at = _aware(row.verified_at)
        return verified_at is not None and datetime.now(UTC) - verified_at <= VERIFIED_CONSUME_WINDOW

    @staticmethod
    async def consume_verified_phone(session: AsyncSession, *, phone: str) -> bool:
        """Claim a recently verified challenge for ``phone`` (single-use)."""
        normalized = normalize_number(phone)
        if not normalized:
            return False
        stmt = scope_select(
            select(PhoneOtpChallenge).where(
                PhoneOtpChallenge.phone == normalized,
                PhoneOtpChallenge.purpose == PURPOSE,
                PhoneOtpChallenge.verified_at.is_not(None),
                PhoneOtpChallenge.consumed_at.is_(None),
            ),
            PhoneOtpChallenge,
        ).order_by(PhoneOtpChallenge.verified_at.desc()).limit(1)
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return False
        verified_at = _aware(row.verified_at)
        if verified_at is None or datetime.now(UTC) - verified_at > VERIFIED_CONSUME_WINDOW:
            return False
        row.consumed_at = datetime.now(UTC)
        await session.flush()
        return True


async def consume_verified_phone(session: AsyncSession, *, phone: str) -> bool:
    """Module-level shortcut used by the admission service."""
    return await GuardianOtpService.consume_verified_phone(session, phone=phone)
