"""Secure guardian onboarding link for post-approval admission completion.

The college captures the initial ~20-30% (identity/core admission). After
enrolment/approval, a time-limited signed link is sent to the verified
guardian WhatsApp number so the parent can complete remaining details.

Security model:
- HMAC-SHA256 signed token (server secret). No DB migration required.
- Token binds admission_id + institution_id + guardian phone + expiry + purpose.
- Public endpoints verify signature/expiry and re-resolve the admission inside the
  token's tenant; guardian phone must still match the verified admission phone.
- Only parent-fillable fields are accepted; office_use / workflow / approval /
  identity-lock / fee-structure decisions remain admin-only.
- The raw token is only returned to the caller and sent via WhatsApp; never logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tenancy.context import tenant_scope
from app.core.tenancy.repository import scope_select
from app.core.time import utc_now
from app.models.admission import Admission
from app.models.institution import Institution
from app.services.whatsapp_service import _mask_phone, normalize_number, phone_to_jid, send_text

logger = logging.getLogger(__name__)

PURPOSE = "admission_onboarding_v1"
DEFAULT_TTL = timedelta(days=7)

# Parent-editable sections. Office use is intentionally excluded (admin-only).
PARENT_ALLOWED_FIELDS = {
    "additional_info",
    "medical_note",
    "medical_observations",
    "siblings",
    "documents",
    "family_photos",
    "notes",
    # subjects are managed via dedicated flow; allow read, not blind overwrite here
}


class OnboardingLinkError(Exception):
    pass


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _secret() -> bytes:
    secret = (settings.QR_SECRET_KEY or settings.JWT_SECRET or "").strip()
    if not secret or secret == "change-me":
        raise OnboardingLinkError("Server secret is not configured for onboarding links")
    return secret.encode("utf-8")


def _sign(payload_b64: str) -> str:
    mac = hmac.new(_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return _b64url_encode(mac)


def issue_token(*, admission_id: str, institution_id: str, guardian_phone: str, ttl: timedelta = DEFAULT_TTL) -> tuple[str, datetime]:
    phone = normalize_number(guardian_phone) or ""
    if not phone:
        raise OnboardingLinkError("Admission has no valid guardian phone")
    exp = utc_now() + ttl
    payload = {
        "v": 1,
        "p": PURPOSE,
        "aid": admission_id,
        "tid": institution_id,
        "ph": phone[-4:],  # binding hint, not full phone
        "exp": int(exp.timestamp()),
    }
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _sign(payload_b64)
    return f"{payload_b64}.{sig}", exp


def verify_token(token: str) -> dict[str, Any]:
    try:
        payload_b64, sig = token.rsplit(".", 1)
    except ValueError as exc:
        raise OnboardingLinkError("Invalid onboarding link") from exc
    expected = _sign(payload_b64)
    if not hmac.compare_digest(expected, sig):
        raise OnboardingLinkError("Invalid onboarding link")
    try:
        payload = json.loads(_b64url_decode(payload_b64))
    except Exception as exc:
        raise OnboardingLinkError("Invalid onboarding link") from exc
    if payload.get("p") != PURPOSE or payload.get("v") != 1:
        raise OnboardingLinkError("Invalid onboarding link")
    exp = int(payload.get("exp") or 0)
    if datetime.fromtimestamp(exp, tz=UTC) < utc_now():
        raise OnboardingLinkError("This onboarding link has expired")
    for key in ("aid", "tid", "ph"):
        if not payload.get(key):
            raise OnboardingLinkError("Invalid onboarding link")
    return payload


def _clean_name(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(str(value).replace("*", " ").split())


async def _institution_name(session: AsyncSession, institution_id: str) -> str | None:
    inst = (
        await session.execute(scope_select(select(Institution).where(Institution.id == institution_id), Institution))
    ).scalar_one_or_none()
    if inst is None:
        return None
    return (_clean_name(inst.display_name) or _clean_name(inst.name)) or None


def build_onboarding_url(token: str) -> str:
    base = (settings.PUBLIC_APP_URL or "http://localhost:5173").rstrip("/")
    return f"{base}/onboard/admission/{token}"


def format_onboarding_link_message(*, parent_name: str | None, student_name: str | None, institution_name: str | None, link: str) -> str:
    parent = _clean_name(parent_name) or "Parent"
    institution = _clean_name(institution_name) or "IntelliAttend"
    student = _clean_name(student_name)
    who = f"*{student}*" if student else "your child"
    return (
        f"Good Morning *{parent}*,\n\n"
        f"*{institution}* admission onboarding (next step)\n\n"
        f"Please complete the remaining admission details for {who} using this secure link:\n{link}\n\n"
        "This link is for the verified guardian of this admission. Do not share it publicly.\n\n"
        "Warm regards,\n"
        f"*{institution}* | _Powered by IntelliAttend_"
    )


async def send_onboarding_link(session: AsyncSession, *, admission_id: str, actor_id: str | None = None) -> dict[str, Any]:
    admission = (
        await session.execute(scope_select(select(Admission).where(Admission.id == admission_id), Admission))
    ).scalar_one_or_none()
    if admission is None:
        raise OnboardingLinkError("Admission not found")
    if admission.deleted_at is not None:
        raise OnboardingLinkError("This admission is deleted")
    if admission.state not in ("approved", "student"):
        raise OnboardingLinkError("Onboarding link can be sent after approval/enrolment")
    if admission.guardian_phone_verified_at is None:
        raise OnboardingLinkError("Guardian phone must be verified before sending the onboarding link")
    phone = normalize_number(admission.guardian_phone or "")
    if not phone:
        raise OnboardingLinkError("Admission has no valid guardian phone")
    if not (settings.OPENWA_ENABLED and settings.GUARDIAN_OTP_WHATSAPP_ENABLED):
        raise OnboardingLinkError("WhatsApp messaging is not configured")

    token, exp = issue_token(
        admission_id=admission.id,
        institution_id=admission.institution_id,
        guardian_phone=phone,
    )
    link = build_onboarding_url(token)
    message = format_onboarding_link_message(
        parent_name=admission.guardian_name,
        student_name=admission.student_name,
        institution_name=await _institution_name(session, admission.institution_id),
        link=link,
    )
    jid = phone_to_jid(phone)
    if not jid:
        raise OnboardingLinkError("Admission has no valid guardian phone")
    result = await send_text(jid, message, idempotency_key=f"admission-onboard-{admission.id}-{int(exp.timestamp())}")
    if result is None:
        from app.services.whatsapp_service import get_session_status
        gw = await get_session_status()
        if not gw.get("ready", False):
            raise OnboardingLinkError(
                f"WhatsApp gateway is not connected (session status: {gw.get('status') or 'unknown'})"
            )
        raise OnboardingLinkError("Could not send the onboarding link via WhatsApp")

    logger.info("admission onboarding link accepted for %s (admission=%s by=%s)", _mask_phone(phone), admission.id, actor_id)
    return {
        "sent": True,
        "delivery_status": "accepted",
        "masked_phone": _mask_phone(phone),
        "expires_at": exp.isoformat(),
        "admission_id": admission.id,
    }


async def resolve_public_admission(token: str) -> dict[str, Any]:
    payload = verify_token(token)
    aid = str(payload["aid"])
    tid = str(payload["tid"])
    phone_hint = str(payload["ph"])
    async with get_session_factory()() as session:
        with tenant_scope(tid, role="admin", status="active"):
            admission = (
                await session.execute(scope_select(select(Admission).where(Admission.id == aid), Admission))
            ).scalar_one_or_none()
            if admission is None or admission.deleted_at is not None:
                raise OnboardingLinkError("Admission not found")
            phone = normalize_number(admission.guardian_phone or "")
            if not phone or not phone.endswith(phone_hint):
                raise OnboardingLinkError("This onboarding link is no longer valid")

            # Reuse the canonical admission read (assembles nested sections safely).
            from app.services.admission_service import AdmissionService
            detail = await AdmissionService.get(session, aid)
            if not detail:
                raise OnboardingLinkError("Admission not found")
            # Return only fields the guardian needs (no admin/office-use internals).
            return {
                "id": detail.get("id"),
                "institution_id": detail.get("institution_id"),
                "student_name": detail.get("student_name"),
                "application_no": detail.get("application_no"),
                "state": detail.get("state"),
                "guardian_name": detail.get("guardian_name"),
                "guardian_phone_masked": _mask_phone(phone),
                "additional_info": detail.get("additional_info"),
                "medical_note": detail.get("medical_note"),
                "medical_observations": detail.get("medical_observations") or [],
                "siblings": detail.get("siblings") or [],
                "documents": detail.get("documents") or [],
                "family_photos": detail.get("family_photos") or [],
                "notes": detail.get("notes") or [],
                "onboarding_tabs": detail.get("onboarding_tabs") or {},
            }


def _filter_parent_payload(body: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in PARENT_ALLOWED_FIELDS:
        if k in body:
            out[k] = body[k]
    return out


async def apply_public_update(token: str, body: dict[str, Any]) -> dict[str, Any]:
    payload = verify_token(token)
    aid = str(payload["aid"])
    tid = str(payload["tid"])
    phone_hint = str(payload["ph"])
    update = _filter_parent_payload(body)
    if not update:
        raise OnboardingLinkError("No editable fields provided")

    async with get_session_factory()() as session:
        with tenant_scope(tid, role="admin", status="active"):
            admission = (
                await session.execute(scope_select(select(Admission).where(Admission.id == aid), Admission))
            ).scalar_one_or_none()
            if admission is None or admission.deleted_at is not None:
                raise OnboardingLinkError("Admission not found")
            phone = normalize_number(admission.guardian_phone or "")
            if not phone or not phone.endswith(phone_hint):
                raise OnboardingLinkError("This onboarding link is no longer valid")
            if admission.state in ("cancelled", "rejected"):
                raise OnboardingLinkError("This admission cannot be edited")

            # Use canonical nested sync helpers (no identity/workflow/state mutation).
            from app.services.admission_service import AdmissionService
            try:
                inst = admission.institution_id
                if "additional_info" in update:
                    await AdmissionService._sync_additional_info(session, admission.id, update.get("additional_info"), inst)
                if "medical_note" in update or "medical_observations" in update:
                    med = {}
                    if "medical_note" in update:
                        med["medical_note"] = update.get("medical_note")
                    if "medical_observations" in update:
                        med["medical_observations"] = update.get("medical_observations")
                    await AdmissionService._sync_medical(session, admission, med, inst)
                if "siblings" in update:
                    await AdmissionService._sync_siblings(session, admission.id, update.get("siblings"), inst)
                if "documents" in update:
                    await AdmissionService._sync_documents(session, admission.id, update.get("documents"), inst)
                if "family_photos" in update:
                    await AdmissionService._sync_family_photos(session, admission.id, update.get("family_photos"), inst)
                if "notes" in update:
                    await AdmissionService._sync_notes(session, admission.id, update.get("notes"), inst, recorded_by="guardian-link")
                await session.commit()
            except OnboardingLinkError:
                await session.rollback()
                raise
            except Exception as exc:
                await session.rollback()
                raise OnboardingLinkError(str(exc)) from exc
            return {"ok": True, "admission_id": aid}


from app.core.database import get_session_factory  # noqa: E402
