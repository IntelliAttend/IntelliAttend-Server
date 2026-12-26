"""Guardian phone OTP — WhatsApp verification for admission guardians.

Reuses the existing OpenWA gateway individual-chat delivery (the same path
faculty SmartBoard PINs take). Codes are salted SHA-256 hashes, expire in
10 minutes, allow 5 attempts, enforce a 30s resend cooldown and a
5-per-hour cap per number.

Two issuance modes share one challenge lifecycle:

* phone-only (pre-admission, the wizard): the verified stamp is consumed
  onto the admission at create/update time;
* admission-bound (the approval dialog): the challenge is bound to one
  admission + its stored guardian phone, and a successful verify stamps
  that admission directly. When the institution setting
  ``guardian_phone_otp_required`` is on, approval is refused until the
  admission's ``guardian_phone_verified_at`` stamp is present.

A provider "accepted" result is reported as ``delivery_status="accepted"``
— never as delivered. Plaintext codes are never stored or logged (the
local-dev ``OTP_DEV_ECHO`` surface is refused at boot in production).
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
from app.core.settings import get_setting
from app.core.tenancy.audit import record_tenant_audit
from app.core.tenancy.repository import scope_select, stamp_instance
from app.core.time import utc_now
from app.models.admission import Admission
from app.models.institution import Institution
from app.models.phone_otp import PhoneOtpChallenge
from app.services.whatsapp_service import (
    _mask_phone,
    get_session_status,
    normalize_number,
    phone_to_jid,
    send_text,
)

logger = logging.getLogger(__name__)


def _log_phone(value: str | None) -> str:
    """Non-reversible log reference for a phone number."""
    if not value:
        return "-"
    return "phone#" + __import__("hashlib").sha256(str(value).encode("utf-8")).hexdigest()[:10]

PURPOSE = "guardian_phone"
EMPLOYEE_PURPOSE = "employee_phone"
CODE_TTL = timedelta(minutes=10)
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = 5
VERIFIED_CONSUME_WINDOW = timedelta(minutes=30)
# Send-rate windows: (window, cap) per guardian phone, plus a stricter
# per-admission cap for admission-bound codes, and a lockout before a new
# code may be issued after a challenge was exhausted by failed attempts.
PHONE_SEND_WINDOWS: tuple[tuple[timedelta, int], ...] = (
    (timedelta(minutes=15), 5),
    (timedelta(hours=24), 10),
)
ADMISSION_SEND_WINDOW = timedelta(minutes=5)
ADMISSION_SEND_CAP = 3
FAILURE_LOCKOUT = timedelta(minutes=15)


class OtpError(Exception):
    """User-correctable OTP failure (bad code, expired, cooldown...)."""


class OtpDeliveryError(OtpError):
    """The code could not be delivered (gateway unconfigured/down)."""


class OtpNotFoundError(OtpError):
    """The named admission does not exist in this tenant."""


class GuardianOtpRequiredError(OtpError):
    """Approval was attempted before guardian-phone OTP verification."""


def _clean_name(value: str | None) -> str:
    """Collapse whitespace and strip WhatsApp markup chars from a display name."""
    if not value:
        return ""
    return " ".join(str(value).replace("*", " ").split())


def _possessive(name: str) -> str:
    """``Aarav`` -> ``Aarav’s``; names already ending in s/’ take only ``’``."""
    if name.endswith(("s", "S", "’", "'")):
        return f"{name}’"
    return f"{name}’s"


def format_guardian_otp_message(
    *,
    parent_name: str | None,
    institution_name: str | None,
    student_name: str | None,
    code: str,
) -> str:
    """The admission welcome + OTP message, personalised from real records."""
    parent = _clean_name(parent_name) or "Parent"
    institution = _clean_name(institution_name) or "IntelliAttend"
    student = _clean_name(student_name)
    journey = (
        f"begin *{_possessive(student)}* Admission journey via *IntelliAttend*"
        if student
        else "begin the Admission journey via *IntelliAttend*"
    )
    return (
        f"Good Morning *{parent}*,\n\n"
        f"Welcome to *{institution}*! We are delighted to {journey}.\n\n"
        f"*Admission OTP:* *{code}* (Valid for 10 mins)\n\n"
        "Please keep this code confidential. Do not share it with anyone "
        "except the authorized admission representative.\n\n"
        "Warm regards,\n"
        f"*{institution}* | _Powered by IntelliAttend_"
    )


def format_admission_welcome_message(
    *,
    parent_name: str | None,
    institution_name: str | None,
    student_name: str | None,
) -> str:
    """Post-approval welcome message. Contains no code or secret."""
    parent = _clean_name(parent_name) or "Parent"
    institution = _clean_name(institution_name) or "IntelliAttend"
    student = _clean_name(student_name)
    middle = (
        f"Welcome to *{institution}*! We are delighted to begin "
        f"*{_possessive(student)}* admission journey via *IntelliAttend*."
        if student
        else f"Welcome to *{institution}*! We are delighted to confirm this admission via *IntelliAttend*."
    )
    return (
        f"Good Morning *{parent}*,\n\n"
        f"*Admission Approved*\n\n"
        f"{middle}\n\n"
        "Our admissions office will share the next steps with you shortly. "
        "Please keep your admission details safe.\n\n"
        "Warm regards,\n"
        f"*{institution}* | _Powered by IntelliAttend_"
    )


def format_employee_otp_message(
    *,
    employee_name: str | None,
    institution_name: str | None,
    code: str,
) -> str:
    """Employee enrollment OTP message (Enroll Employee wizard, phone-only)."""
    name = _clean_name(employee_name) or "Employee"
    institution = _clean_name(institution_name) or "IntelliAttend"
    return (
        f"Good Morning *{name}*,\n\n"
        f"Welcome to *{institution}*! Your employee enrollment is being verified.\n\n"
        f"*Employee OTP:* *{code}* (Valid for 10 mins)\n\n"
        "Please keep this code confidential. Do not share it with anyone "
        "except the authorized enrollment representative.\n\n"
        "Warm regards,\n"
        f"*{institution}* | _Powered by IntelliAttend_"
    )


async def guardian_phone_otp_required(session: AsyncSession) -> bool:
    """Whether this institution gates approval on guardian-phone OTP."""
    return await get_setting("guardian_phone_otp_required", session=session) is True


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _hash(salt: str, code: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


async def _latest(
    session: AsyncSession,
    phone: str,
    *,
    unconsumed_only: bool = False,
    admission_id: str | None = None,
    unbound_only: bool = False,
    for_update: bool = False,
    purpose: str = PURPOSE,
) -> PhoneOtpChallenge | None:
    stmt = scope_select(
        select(PhoneOtpChallenge).where(
            PhoneOtpChallenge.phone == phone,
            PhoneOtpChallenge.purpose == purpose,
        ),
        PhoneOtpChallenge,
    )
    if admission_id is not None:
        stmt = stmt.where(PhoneOtpChallenge.admission_id == admission_id)
    if unbound_only:
        stmt = stmt.where(PhoneOtpChallenge.admission_id.is_(None))
    if unconsumed_only:
        stmt = stmt.where(PhoneOtpChallenge.consumed_at.is_(None))
    stmt = stmt.order_by(PhoneOtpChallenge.created_at.desc()).limit(1)
    # Row-lock the challenge on PostgreSQL so concurrent verify attempts
    # cannot both consume one code; SQLite (tests) has no FOR UPDATE.
    bind = session.get_bind()
    if for_update and bind is not None and bind.dialect.name != "sqlite":
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def _load_admission(session: AsyncSession, admission_id: str) -> Admission:
    admission = (
        await session.execute(
            scope_select(select(Admission).where(Admission.id == admission_id), Admission)
        )
    ).scalar_one_or_none()
    if admission is None:
        raise OtpNotFoundError("Admission not found")
    return admission


async def _institution_name(session: AsyncSession, institution_id: str | None) -> str | None:
    if not institution_id:
        return None
    inst = (
        await session.execute(
            scope_select(
                select(Institution).where(Institution.id == institution_id), Institution
            )
        )
    ).scalar_one_or_none()
    if inst is None:
        return None
    return (_clean_name(inst.display_name) or _clean_name(inst.name)) or None


async def _tenant_institution_name(session: AsyncSession) -> str | None:
    try:
        from app.core.tenancy.context import get_tenant_context

        ctx = get_tenant_context()
        tenant_id = ctx.tenant_id if ctx is not None else None
    except Exception:  # noqa: BLE001 - name personalisation is best-effort here
        return None
    return await _institution_name(session, tenant_id)


async def _audit(
    session: AsyncSession,
    *,
    actor_id: str | None,
    action: str,
    admission_id: str | None,
    masked_phone: str,
) -> None:
    """Best-effort tenant audit trail; never carries the code or full phone."""
    if not actor_id or not admission_id:
        return
    try:
        from app.core.tenancy.context import get_tenant_context

        ctx = get_tenant_context()
        institution_id = ctx.tenant_id if ctx is not None else None
    except Exception:  # noqa: BLE001 - audit must never break the OTP flow
        return
    if not institution_id:
        return
    try:
        await record_tenant_audit(
            session,
            institution_id=institution_id,
            actor_id=actor_id,
            action=action,
            target_id=admission_id,
            detail={"masked_phone": masked_phone},
        )
    except Exception:  # noqa: BLE001
        logger.warning("guardian OTP audit failed", exc_info=True)


class GuardianOtpService:
    """Stateless helpers over phone_otp_challenges."""

    # ------------------------------------------------------------------
    # issuance
    # ------------------------------------------------------------------
    @staticmethod
    async def _issue(
        session: AsyncSession,
        *,
        phone: str,
        admission_id: str | None = None,
        parent_name: str | None = None,
        student_name: str | None = None,
        institution_name: str | None = None,
        actor_id: str | None = None,
        purpose: str = PURPOSE,
        message_builder: Any = None,
    ) -> dict[str, Any]:
        normalized = normalize_number(phone)
        if not normalized:
            raise OtpError(
                "Enter a valid guardian phone number on the admission"
                if admission_id
                else "Enter a valid phone number"
            )

        now = utc_now()
        latest = await _latest(session, normalized, purpose=purpose)
        if latest is not None:
            created = _aware(latest.created_at)
            if created is not None and now - created < RESEND_COOLDOWN:
                remaining = int((RESEND_COOLDOWN - (now - created)).total_seconds()) + 1
                raise OtpError(f"Please wait {remaining}s before requesting another code")
            # Exhausted-by-failures lockout: no fresh code until 15 minutes
            # after the last failed attempt (updated_at moves on each try).
            if (
                latest.attempts >= MAX_ATTEMPTS
                and latest.verified_at is None
                and latest.consumed_at is None
            ):
                last_try = _aware(latest.updated_at) or created
                if last_try is not None and now - last_try < FAILURE_LOCKOUT:
                    remaining_min = int((FAILURE_LOCKOUT - (now - last_try)).total_seconds() // 60) + 1
                    raise OtpError(
                        f"Too many incorrect attempts. Request a new code in {remaining_min} minute(s)."
                    )

        async def _count(since: datetime, *, for_admission: bool = False) -> int:
            stmt = (
                select(func.count())
                .select_from(PhoneOtpChallenge)
                .where(
                    PhoneOtpChallenge.phone == normalized,
                    PhoneOtpChallenge.purpose == purpose,
                    PhoneOtpChallenge.created_at > since,
                )
            )
            if for_admission and admission_id:
                stmt = stmt.where(PhoneOtpChallenge.admission_id == admission_id)
            return int(
                (await session.execute(scope_select(stmt, PhoneOtpChallenge))).scalar() or 0
            )

        if admission_id and await _count(now - ADMISSION_SEND_WINDOW, for_admission=True) >= ADMISSION_SEND_CAP:
            raise OtpError("Too many codes requested for this admission. Try again later.")
        for window, cap in PHONE_SEND_WINDOWS:
            if await _count(now - window) >= cap:
                raise OtpError("Too many codes requested for this number. Try again later.")

        deliverable = bool(settings.OPENWA_ENABLED and settings.GUARDIAN_OTP_WHATSAPP_ENABLED)
        if not deliverable and not settings.OTP_DEV_ECHO:
            if admission_id:
                raise OtpDeliveryError(
                    "WhatsApp messaging is not configured on this server, so the "
                    "admission OTP cannot be sent. Connect the WhatsApp gateway "
                    "and try again."
                )
            raise OtpDeliveryError(
                "WhatsApp OTP is not configured on this server yet. "
                "You can continue without verification."
            )

        # A freshly issued code supersedes every earlier unconsumed code
        # for this number, bound or unbound.
        previous = (
            await session.execute(
                scope_select(
                    select(PhoneOtpChallenge).where(
                        PhoneOtpChallenge.phone == normalized,
                        PhoneOtpChallenge.purpose == purpose,
                        PhoneOtpChallenge.consumed_at.is_(None),
                    ),
                    PhoneOtpChallenge,
                )
            )
        ).scalars().all()
        for old in previous:
            old.consumed_at = now
        if previous:
            await session.flush()

        code = f"{secrets.randbelow(1_000_000):06d}"
        salt = uuid4().hex[:16]
        row = PhoneOtpChallenge(
            purpose=purpose,
            phone=normalized,
            admission_id=admission_id,
            code_hash=_hash(salt, code),
            salt=salt,
            expires_at=now + CODE_TTL,
        )
        stamp_instance(row)
        session.add(row)
        await session.flush()

        provider_message_id: str | None = None
        if deliverable:
            jid = phone_to_jid(normalized)
            message = (
                message_builder(code)
                if message_builder is not None
                else format_guardian_otp_message(
                    parent_name=parent_name,
                    institution_name=institution_name,
                    student_name=student_name,
                    code=code,
                )
            )
            result = (
                await send_text(jid, message, idempotency_key=row.id) if jid else None
            )
            if result is None:
                await session.delete(row)
                await session.flush()
                gw = await get_session_status()
                if not gw.get("ready", False):
                    status = gw.get("status") or "unknown"
                    raise OtpDeliveryError(
                        "WhatsApp gateway is not connected right now "
                        f"(session status: {status}). Reconnect the WhatsApp session in OpenWA and try again."
                    )
                raise OtpDeliveryError(
                    "Could not send the WhatsApp code. Check the number and try again."
                )
            raw_id = result.get("messageId") or result.get("message_id") or result.get("id")
            if raw_id:
                provider_message_id = str(raw_id)[:160]
                row.provider_message_id = provider_message_id
                await session.flush()

        logger.info("phone OTP issued for %s", _log_phone(normalized))
        if settings.OTP_DEV_ECHO:
            # Local/dev demo only: surface the code in logs so the flow can be
            # proven without a real WhatsApp number. Refused in production.
            logger.info("DEV OTP issued for %s", _log_phone(normalized))
        await _audit(
            session,
            actor_id=actor_id,
            action="employee_otp.sent" if purpose == EMPLOYEE_PURPOSE else "guardian_otp.sent",
            admission_id=admission_id,
            masked_phone=_mask_phone(normalized),
        )
        return {
            "sent": True,
            "masked_phone": _mask_phone(normalized),
            "expires_in_seconds": int(CODE_TTL.total_seconds()),
            "resend_after_seconds": int(RESEND_COOLDOWN.total_seconds()),
            # The gateway accepted the send; delivery is NOT confirmed.
            "delivery_status": "accepted" if deliverable else "dev_echo",
            "provider_message_id": provider_message_id,
            "admission_id": admission_id,
        }

    @staticmethod
    async def send_guardian_otp(
        session: AsyncSession,
        *,
        phone: str,
        admission_id: str | None = None,
        parent_name: str | None = None,
        student_name: str | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        if admission_id:
            # Server-side record wins over any client-supplied phone/name.
            return await GuardianOtpService.send_admission_otp(
                session, admission_id=admission_id, actor_id=actor_id
            )
        return await GuardianOtpService._issue(
            session,
            phone=phone,
            parent_name=parent_name,
            student_name=student_name,
            institution_name=await _tenant_institution_name(session),
            actor_id=actor_id,
        )

    @staticmethod
    async def send_admission_otp(
        session: AsyncSession, *, admission_id: str, actor_id: str | None = None
    ) -> dict[str, Any]:
        """Issue an OTP bound to one admission and its stored guardian phone."""
        admission = await _load_admission(session, admission_id)
        if admission.deleted_at is not None:
            raise OtpError("This admission is deleted and read-only")
        if admission.state in ("approved", "student"):
            raise OtpError("This admission is already approved")
        if admission.state in ("cancelled", "rejected"):
            raise OtpError("This admission can no longer be approved")
        if admission.guardian_phone_verified_at is not None:
            raise OtpError("Guardian phone is already verified for this admission")
        if not admission.guardian_phone:
            raise OtpError("Add the guardian phone number to this admission first")
        return await GuardianOtpService._issue(
            session,
            phone=admission.guardian_phone,
            admission_id=admission.id,
            parent_name=admission.guardian_name,
            student_name=admission.student_name,
            institution_name=await _institution_name(session, admission.institution_id),
            actor_id=actor_id,
        )

    # ------------------------------------------------------------------
    # verification
    # ------------------------------------------------------------------
    @staticmethod
    async def _verify_row(
        session: AsyncSession,
        *,
        normalized: str,
        code: str,
        admission_id: str | None = None,
        unbound_only: bool = False,
        purpose: str = PURPOSE,
    ) -> PhoneOtpChallenge:
        cleaned = (code or "").strip()
        if not (cleaned.isdigit() and len(cleaned) == 6):
            raise OtpError("Enter the six-digit code")
        row = await _latest(
            session,
            normalized,
            unconsumed_only=True,
            admission_id=admission_id,
            unbound_only=unbound_only,
            for_update=True,
            purpose=purpose,
        )
        if row is None:
            raise OtpError(
                "No verification code was requested for this admission"
                if admission_id
                else "No verification code was requested for this number"
            )
        if row.verified_at is not None:
            # A verified challenge must not be re-verified (prevents wrong-code
            # acceptance and code reuse). Consumption happens separately via the
            # single-use consume flow.
            raise OtpError("This code has already been verified. Request a new code if needed.")

        now = utc_now()
        expires = _aware(row.expires_at)
        if expires is not None and now > expires:
            raise OtpError("This code has expired. Request a new one.")
        if row.attempts >= MAX_ATTEMPTS:
            raise OtpError("Too many incorrect attempts. Request a new code.")

        if not hmac.compare_digest(_hash(row.salt, cleaned), row.code_hash):
            row.attempts += 1
            await session.flush()
            remaining = MAX_ATTEMPTS - row.attempts
            raise OtpError(f"Incorrect code ({remaining} attempt(s) left)")

        row.verified_at = now
        await session.flush()
        logger.info("phone verified %s", _log_phone(normalized))
        return row

    @staticmethod
    async def verify_guardian_otp(
        session: AsyncSession,
        *,
        phone: str,
        code: str,
        admission_id: str | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        if admission_id:
            return await GuardianOtpService.verify_admission_otp(
                session, admission_id=admission_id, code=code, actor_id=actor_id
            )
        normalized = normalize_number(phone)
        if not normalized:
            raise OtpError("Enter a valid phone number")
        row = await GuardianOtpService._verify_row(
            session, normalized=normalized, code=code, unbound_only=True
        )
        return {"verified": True, "verified_at": _aware(row.verified_at).isoformat()}

    @staticmethod
    async def verify_admission_otp(
        session: AsyncSession, *, admission_id: str, code: str, actor_id: str | None = None
    ) -> dict[str, Any]:
        """Verify an admission-bound code and stamp the admission (single-use)."""
        admission = await _load_admission(session, admission_id)
        if admission.deleted_at is not None:
            raise OtpError("This admission is deleted and read-only")
        if admission.guardian_phone_verified_at is not None:
            raise OtpError("Guardian phone is already verified for this admission")
        normalized = normalize_number(admission.guardian_phone or "")
        if not normalized:
            raise OtpError("Add a valid guardian phone number to this admission first")
        row = await GuardianOtpService._verify_row(
            session, normalized=normalized, code=code, admission_id=admission.id
        )
        now = utc_now()
        row.consumed_at = now
        admission.guardian_phone_verified_at = now
        admission.guardian_phone_verified_by = actor_id
        await session.flush()
        await _audit(
            session,
            actor_id=actor_id,
            action="guardian_otp.verified",
            admission_id=admission.id,
            masked_phone=_mask_phone(normalized),
        )
        return {
            "verified": True,
            "verified_at": now.isoformat(),
            "admission_id": admission.id,
            "guardian_phone_verified_by": actor_id,
            "masked_phone": _mask_phone(normalized),
        }

    # ------------------------------------------------------------------
    # employee phone OTP (phone-only; Enroll Employee wizard parity with
    # the admission guardian wizard). Same challenge lifecycle, separate
    # purpose so employee and guardian codes never consume each other.
    # ------------------------------------------------------------------
    @staticmethod
    async def send_employee_phone_otp(
        session: AsyncSession,
        *,
        phone: str,
        employee_name: str | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        institution_name = await _tenant_institution_name(session)
        return await GuardianOtpService._issue(
            session,
            phone=phone,
            purpose=EMPLOYEE_PURPOSE,
            actor_id=actor_id,
            message_builder=lambda code: format_employee_otp_message(
                employee_name=employee_name,
                institution_name=institution_name,
                code=code,
            ),
        )

    @staticmethod
    async def verify_employee_phone_otp(
        session: AsyncSession,
        *,
        phone: str,
        code: str,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        normalized = normalize_number(phone)
        if not normalized:
            raise OtpError("Enter a valid phone number")
        row = await GuardianOtpService._verify_row(
            session, normalized=normalized, code=code, unbound_only=True, purpose=EMPLOYEE_PURPOSE
        )
        return {
            "verified": True,
            "verified_at": _aware(row.verified_at).isoformat(),
            "masked_phone": _mask_phone(normalized),
        }

    @staticmethod
    async def consume_employee_verified_phone(session: AsyncSession, *, phone: str) -> bool:
        """Claim a recently verified employee-phone challenge (single-use)."""
        return await GuardianOtpService.consume_verified_phone(
            session, phone=phone, purpose=EMPLOYEE_PURPOSE
        )

    # ------------------------------------------------------------------
    # approval gate + legacy consume helpers
    # ------------------------------------------------------------------
    @staticmethod
    async def assert_guardian_verified_for_approval(
        session: AsyncSession, admission: Admission
    ) -> None:
        """Refuse approval when this institution requires OTP verification."""
        if not await guardian_phone_otp_required(session):
            return
        if admission.guardian_phone_verified_at is None or not admission.guardian_phone:
            raise GuardianOtpRequiredError(
                "Verify the guardian phone number by WhatsApp OTP before "
                "approving this admission."
            )

    @staticmethod
    async def send_admission_welcome(session: AsyncSession, admission: Admission) -> bool:
        """Best-effort WhatsApp welcome after approval. Never raises.

        Sent only to a guardian phone already OTP-verified on this
        admission, so an unverified mistyped number never receives it.
        The idempotency key is stable per admission, so a repeated call
        within the gateway's retention window cannot double-send.
        """
        try:
            if admission.guardian_phone_verified_at is None:
                return False
            if not (settings.OPENWA_ENABLED and settings.GUARDIAN_OTP_WHATSAPP_ENABLED):
                return False
            normalized = normalize_number(admission.guardian_phone or "")
            jid = phone_to_jid(normalized) if normalized else None
            if not jid:
                return False
            message = format_admission_welcome_message(
                parent_name=admission.guardian_name,
                institution_name=await _institution_name(session, admission.institution_id),
                student_name=admission.student_name,
            )
            result = await send_text(
                jid, message, idempotency_key=f"admission-welcome-{admission.id}"
            )
            if result is None:
                logger.warning(
                    "admission welcome not accepted by gateway for %s",
                    _mask_phone(normalized or ""),
                )
                return False
            logger.info(
                "admission welcome accepted for %s", _mask_phone(normalized or "")
            )
            return True
        except Exception:  # noqa: BLE001 - welcome must never fail approval
            logger.warning("admission welcome failed", exc_info=True)
            return False

    @staticmethod
    async def has_verified_phone(session: AsyncSession, *, phone: str, purpose: str = PURPOSE) -> bool:
        """Non-consuming peek: a verified, unconsumed challenge exists in-window."""
        normalized = normalize_number(phone)
        if not normalized:
            return False
        stmt = scope_select(
            select(PhoneOtpChallenge).where(
                PhoneOtpChallenge.phone == normalized,
                PhoneOtpChallenge.purpose == purpose,
                PhoneOtpChallenge.admission_id.is_(None),
                PhoneOtpChallenge.verified_at.is_not(None),
                PhoneOtpChallenge.consumed_at.is_(None),
            ),
            PhoneOtpChallenge,
        ).order_by(PhoneOtpChallenge.verified_at.desc()).limit(1)
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return False
        verified_at = _aware(row.verified_at)
        return verified_at is not None and utc_now() - verified_at <= VERIFIED_CONSUME_WINDOW

    @staticmethod
    async def consume_verified_phone(session: AsyncSession, *, phone: str, purpose: str = PURPOSE) -> bool:
        """Claim a recently verified challenge for ``phone`` (single-use)."""
        normalized = normalize_number(phone)
        if not normalized:
            return False
        stmt = scope_select(
            select(PhoneOtpChallenge).where(
                PhoneOtpChallenge.phone == normalized,
                PhoneOtpChallenge.purpose == purpose,
                PhoneOtpChallenge.admission_id.is_(None),
                PhoneOtpChallenge.verified_at.is_not(None),
                PhoneOtpChallenge.consumed_at.is_(None),
            ),
            PhoneOtpChallenge,
        ).order_by(PhoneOtpChallenge.verified_at.desc()).limit(1)
        # Row-lock on PostgreSQL so concurrent consumes cannot both claim
        # the same verified challenge (atomic single-use). SQLite (tests)
        # has no FOR UPDATE — same guard as _latest.
        bind = session.get_bind()
        if bind is not None and bind.dialect.name != "sqlite":
            stmt = stmt.with_for_update()
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return False
        verified_at = _aware(row.verified_at)
        if verified_at is None or utc_now() - verified_at > VERIFIED_CONSUME_WINDOW:
            return False
        row.consumed_at = utc_now()
        await session.flush()
        return True


async def consume_verified_phone(session: AsyncSession, *, phone: str, purpose: str = PURPOSE) -> bool:
    """Module-level shortcut used by the admission service."""
    return await GuardianOtpService.consume_verified_phone(session, phone=phone, purpose=purpose)
