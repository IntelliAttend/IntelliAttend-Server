"""Guardian phone OTP for admissions — WhatsApp first, SMS fallback.

Staff enter a guardian's number in the admission wizard; this sends a
numeric code (Meta *authentication* template format: the code is the whole
message, 5-minute expiry) and verifies it. The verified number then locks
on the admission — and that verification doubles as the parent's opt-in to
receive attendance alerts on WhatsApp.

Codes are SHA-256 hashed and held in Redis via RuntimeStateStore (never
logged in plain text), with a 5-attempt lockout, mirroring the existing
user OTP. The OTP is requested by staff during admission, so the campaign
DND registry is not consulted here.

shortcut: codes live in Redis, not a DB table, so verified_at is returned
to the caller rather than persisted. Add a guardian_otp_verifications
table when opt-in consent must persist for audit.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets

from app.core.time import utc_now
from app.services.messaging_service import CommunicationBlockedError, MessagingService
from app.services.runtime_state_store import runtime_state_store
from app.services.whatsapp_service import _mask_phone, normalize_number, send_whatsapp_text
from app.services.whatsapp_templates import render_template

logger = logging.getLogger(__name__)

OTP_TTL_SECONDS = 300
MAX_ATTEMPTS = 5


class GuardianOtpError(Exception):
    """reason is one of: invalid_phone, unavailable, invalid_or_expired, too_many_attempts."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _normalised(phone: str) -> str:
    normalised = normalize_number(phone)
    if not normalised:
        raise GuardianOtpError("invalid_phone")
    return normalised


async def send_guardian_otp(phone: str) -> dict:
    """Generate and deliver a code. Returns sent/channel/masked_phone/code.

    ``code`` is internal: the router only exposes it as dev_code outside
    production. Delivery tries WhatsApp, then falls back to SMS (some
    guardians are on feature phones) — ``sent`` is False only when both
    channels fail (or the number is on the SMS DND list).
    """
    normalised = _normalised(phone)
    code = "".join(str(secrets.randbelow(10)) for _ in range(6))

    stored = await runtime_state_store.store_guardian_otp(
        normalised, _hash(code), ttl=OTP_TTL_SECONDS
    )
    if not stored:
        raise GuardianOtpError("unavailable")

    text = render_template("guardian_otp", [code])
    channel: str | None = None

    wa = await send_whatsapp_text(phone, text)
    if wa["delivered"]:
        channel = "whatsapp"
    else:
        try:
            # Quota-exempt: an exhausted SMS quota must not block admissions.
            # A platform-disabled SMS channel still stops the fallback.
            sms = await MessagingService.send_sms(
                phone=phone, body=text, event="guardian_otp", quota_exempt=True
            )
            if sms["status"] == "sent":
                channel = "sms"
        except CommunicationBlockedError:
            logger.warning("Guardian OTP SMS fallback blocked by platform settings")

    logger.info(
        "Guardian OTP %s via %s (to=%s)",
        "sent" if channel else "failed",
        channel or "none",
        _mask_phone(phone),
    )
    return {
        "sent": channel is not None,
        "channel": channel,
        "masked_phone": _mask_phone(phone),
        "expires_in_seconds": OTP_TTL_SECONDS,
        "code": code,
    }


async def verify_guardian_otp(phone: str, code: str) -> str:
    """Verify a code, consuming it on success. Returns verified_at (ISO).

    Raises GuardianOtpError with reason invalid_phone / unavailable is not
    raised here (a missing store reads as no code) / invalid_or_expired /
    too_many_attempts.
    """
    normalised = _normalised(phone)
    clean = "".join(ch for ch in str(code or "") if ch.isdigit())

    attempts = await runtime_state_store.guardian_otp_attempt_count(normalised)
    if attempts >= MAX_ATTEMPTS:
        raise GuardianOtpError("too_many_attempts")

    stored = await runtime_state_store.get_guardian_otp(normalised)
    if not stored or not hmac.compare_digest(stored, _hash(clean)):
        await runtime_state_store.increment_guardian_otp_attempt(
            normalised, ttl=OTP_TTL_SECONDS
        )
        raise GuardianOtpError("invalid_or_expired")

    await runtime_state_store.delete_guardian_otp(normalised)
    return utc_now().isoformat()
