"""
WhatsApp Service — OpenWA gateway client.

Two delivery surfaces:
  1. Class attendance reports → WhatsApp groups (see send_attendance_report).
  2. Faculty SmartBoard PIN delivery → individual chats (see send_faculty_pin).

Requires a self-hosted OpenWA gateway (https://github.com/rmyndharis/OpenWA).
Set OPENWA_ENABLED=True and configure OPENWA_API_URL / OPENWA_API_KEY / OPENWA_SESSION_ID.
"""

import asyncio
import hashlib
import logging
import re
import time as _time
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.core import time as time_module
from app.core.config import settings
from app.core.tenancy.repository import scope_select
from app.core.time import current_timezone

logger = logging.getLogger(__name__)


def _log_chat(chat_id: str | None) -> str:
    """Non-reversible reference for a WhatsApp id (it embeds a phone number)."""
    if not chat_id:
        return "-"
    return "chat#" + hashlib.sha256(str(chat_id).encode("utf-8")).hexdigest()[:10]

OPENWA_HEADERS = {
    "Content-Type": "application/json",
}


def _api_url() -> str:
    return settings.OPENWA_API_URL.rstrip("/")


def _auth_headers() -> dict:
    return {**OPENWA_HEADERS, "X-API-Key": settings.OPENWA_API_KEY}


# ── Low-level OpenWA wrappers ────────────────────────────────────────


def _is_retryable_409(response: httpx.Response) -> bool:
    """OpenWA returns 409 for transient page-reload AND for 'session not connected'.

    Only the transient page-reload/in-progress case is safe to retry with the same
    idempotency key. A disconnected session will not recover within a 1s retry.
    """
    try:
        body = (response.text or "").lower()
    except Exception:
        body = ""
    if "not connected" in body or "not ready" in body or "not logged" in body:
        return False
    return True


async def send_text(
    chat_id: str, text: str, *, idempotency_key: str | None = None
) -> dict | None:
    """Send a plain-text message to a WhatsApp chat (group or individual).

    Returns the OpenWA response dict on success, None on failure. A
    successful return means the gateway *accepted* the message — it is
    not proof of delivery to the handset.

    With ``idempotency_key`` the OpenWA Idempotency-Key header is sent
    (same key + same body replays instead of re-sending). A single retry
    is made only for transient OpenWA 409 "page reloading / in-progress"
    responses; a 409 "session not connected" fails fast.
    """
    if not settings.OPENWA_ENABLED:
        logger.debug("WhatsApp disabled — skipping send to %s", _log_chat(chat_id))
        return None

    url = f"{_api_url()}/api/sessions/{settings.OPENWA_SESSION_ID}/messages/send-text"
    payload = {"chatId": chat_id, "text": text}
    headers = _auth_headers()
    if idempotency_key:
        headers = {**headers, "Idempotency-Key": idempotency_key}

    timeout = httpx.Timeout(connect=5.0, read=20.0, write=10.0, pool=5.0)
    attempts = 2 if idempotency_key else 1
    started = _time.monotonic()
    for attempt in range(attempts):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, json=payload, headers=headers)
                if (
                    resp.status_code == 409
                    and attempt + 1 < attempts
                    and _is_retryable_409(resp)
                ):
                    logger.warning(
                        "OpenWA transient 409 sending to %s — retrying once (idempotency key set)",
                        _log_chat(chat_id),
                    )
                    await asyncio.sleep(1)
                    continue
                resp.raise_for_status()
                result: dict[str, Any] = resp.json()
                logger.info(
                    "OpenWA send-text accepted for %s in %.2fs (status=%s)",
                    _log_chat(chat_id),
                    _time.monotonic() - started,
                    resp.status_code,
                )
                return result
        except httpx.HTTPStatusError as exc:
            body = (exc.response.text or "")[:300]
            logger.error(
"OpenWA HTTP %s sending to %s in %.2fs",
                exc.response.status_code,
                _log_chat(chat_id),
                _time.monotonic() - started,
                body,
            )
            return None
        except httpx.TimeoutException as exc:
            logger.error(
                "OpenWA timeout sending to %s in %.2fs: %s",
                _log_chat(chat_id),
                _time.monotonic() - started,
                exc,
            )
            return None
        except Exception as exc:
            logger.error(
                "OpenWA send failed for %s in %.2fs: %s",
                _log_chat(chat_id),
                _time.monotonic() - started,
                exc,
            )
            return None
    return None


async def get_session_status() -> dict[str, Any]:
    """Return OpenWA session status; never raises."""
    if not settings.OPENWA_ENABLED:
        return {"enabled": False, "ready": False, "status": "disabled"}
    url = f"{_api_url()}/api/sessions/{settings.OPENWA_SESSION_ID}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=3.0, read=5.0, write=3.0, pool=3.0)) as client:
            resp = await client.get(url, headers=_auth_headers())
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                status = str(data.get("status") or "").lower()
                return {"enabled": True, "ready": status == "ready", "status": status or "unknown"}
    except Exception as exc:
        logger.warning("OpenWA session status check failed: %s", exc)
        return {"enabled": True, "ready": False, "status": "unreachable"}
    return {"enabled": True, "ready": False, "status": "unknown"}


async def send_image(chat_id: str, image_url: str, caption: str = "") -> dict | None:
    """Send an image with optional caption."""
    if not settings.OPENWA_ENABLED:
        return None

    url = f"{_api_url()}/api/sessions/{settings.OPENWA_SESSION_ID}/messages/send-image"
    payload = {"chatId": chat_id, "image": image_url, "caption": caption}

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json=payload, headers=_auth_headers())
            resp.raise_for_status()
            result: dict[str, Any] = resp.json()
            return result
    except Exception as exc:
        logger.error("OpenWA image send failed for %s: %s", chat_id, exc)
        return None


async def send_document(
    chat_id: str, document_url: str, filename: str = "", caption: str = ""
) -> dict | None:
    """Send a document (PDF, etc.)."""
    if not settings.OPENWA_ENABLED:
        return None

    url = f"{_api_url()}/api/sessions/{settings.OPENWA_SESSION_ID}/messages/send-document"
    payload = {
        "chatId": chat_id,
        "document": document_url,
        "filename": filename,
        "caption": caption,
    }

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json=payload, headers=_auth_headers())
            resp.raise_for_status()
            result: dict[str, Any] = resp.json()
            return result
    except Exception as exc:
        logger.error("OpenWA document send failed for %s: %s", chat_id, exc)
        return None


# ── High-level attendance report ──────────────────────────────────────


async def send_attendance_report(
    group_jid: str,
    course_code: str,
    course_name: str,
    section_id: str,
    room_id: str,
    total_students: int,
    present_count: int,
    absent_count: int,
    absent_names: list[str] | None = None,
    date_str: str | None = None,
) -> dict | None:
    """Format and send an attendance report to a WhatsApp group.

    Args:
        group_jid: WhatsApp group JID (e.g. "120363...@g.us").
        course_code: e.g. "CS101".
        course_name: e.g. "Data Structures".
        section_id: e.g. "CSE-A".
        room_id: e.g. "301".
        total_students: Total enrolled students.
        present_count: Number present.
        absent_count: Number absent.
        absent_names: Optional list of absent student names.
        date_str: Date string (defaults to today).
    """
    if date_str is None:
        date_str = time_module.now().strftime("%d %b %Y")

    pct = (present_count / total_students * 100) if total_students > 0 else 0.0

    lines = [
        "* Attendance Report",
        "",
        f"Course: {course_code} - {course_name}",
        f"Section: {section_id}",
        f"Room: {room_id}",
        f"Date: {date_str}",
        "",
        f"Present: {present_count}/{total_students} ({pct:.0f}%)",
        f"Absent: {absent_count}",
    ]

    if absent_names and len(absent_names) <= 20:
        lines.append("")
        lines.append("Absent students:")
        for i, name in enumerate(absent_names, 1):
            lines.append(f"  {i}. {name}")
    elif absent_names and len(absent_names) > 20:
        lines.append("")
        lines.append(f"Absent: {absent_count} students (see full list in app)")

    text = "\n".join(lines)
    return await send_text(group_jid, text)


# ── Faculty PIN delivery (individual chats) ───────────────────────────



def normalize_number(phone: str | None) -> str | None:
    """Canonicalize a stored phone number to bare digits (no JID suffix).

    Shared by phone_to_jid() (which appends "@c.us") and by sender-number
    verification (which compares against the gateway's connected number).
    """
    if not phone:
        return None
    digits = re.sub(r"\D", "", str(phone))
    if not digits:
        return None
    if digits.startswith("00"):  # international dial-out prefix
        digits = digits[2:]
    cc = settings.WHATSAPP_DEFAULT_COUNTRY_CODE.strip().lstrip("+")
    if len(digits) == 10:
        digits = cc + digits
    elif len(digits) == 11 and digits.startswith("0"):
        digits = cc + digits[1:]
    # Post-normalization: country code + national number (E.164 caps at 15).
    if not (11 <= len(digits) <= 15):
        return None
    return digits


def phone_to_jid(phone: str | None) -> str | None:
    """Normalize a stored phone number into an OpenWA individual-chat JID.

    Accepts formats like "+91 98765 43210", "09876543210", "9876543210",
    "919876543210". 10-digit numbers get WHATSAPP_DEFAULT_COUNTRY_CODE
    prepended. Returns "<countrycode><number>@c.us", or None if the number
    cannot be interpreted as a phone number.
    """
    digits = normalize_number(phone)
    return f"{digits}@c.us" if digits else None


def extract_connected_number(session_info: dict) -> str | None:
    """Pull the connected WhatsApp number out of an OpenWA session payload.

    The field varies by engine/version (whatsapp-web.js exposes client info
    as `me` {user, server}, some versions return `wid` or a flat `number`).
    Returns the raw string (may include the @c.us suffix) or None.
    """
    me = session_info.get("me")
    num: str | None = None
    if isinstance(me, dict):
        num = me.get("user") or me.get("number")
    elif isinstance(me, str):
        num = me
    if not num:
        wid = session_info.get("wid")
        if isinstance(wid, dict):
            num = wid.get("user")
    if not num:
        num = session_info.get("number") or session_info.get("phone")
    return str(num) if num else None


def _mask_phone(phone: str) -> str:
    """Mask all but the last 3 digits for safe logging."""
    digits = re.sub(r"\D", "", phone or "")
    return f"***{digits[-3:]}" if len(digits) >= 3 else "***"


def format_pin_message(faculty_name: str, pin: str, expires_at: datetime | str | None) -> str:
    """Build the WhatsApp body for a faculty SmartBoard PIN.

    Keep the message lean: nothing beyond name and PIN (and an expiry line
    only when the PIN actually has one). An accidental forward leaks nothing
    else. Expiry is rendered in the tenant timezone, never a fixed offset.
    """
    pretty_pin = f"{pin[:3]} {pin[3:]}"
    lines = [
        f"🏫 *{settings.APP_NAME} — SmartBoard PIN*",
        "",
        f"Hello {faculty_name or 'Faculty'},",
        "",
        f"Your SmartBoard PIN: *{pretty_pin}*",
    ]
    if expires_at is not None:
        if isinstance(expires_at, str):
            expires_at = datetime.fromisoformat(expires_at)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        local = expires_at.astimezone(ZoneInfo(current_timezone()))
        lines.append(
            f"Valid until: *{local.strftime('%d %b %Y, %I:%M %p')} {local.tzname()}*"
        )
    lines.extend(
        [
            "",
            "Enter this PIN on the classroom SmartBoard to start your session.",
            "",
            "⚠️ Do not share this PIN with anyone.",
            "To change or revoke it, use the IntelliAttend admin panel.",
        ]
    )
    return "\n".join(lines)


async def _get_faculty_contact(faculty_id: str) -> tuple[str | None, str | None]:
    """Return (name, phone) for a faculty user, or (None, None) if not found."""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.user import User

    factory = get_session_factory()
    async with factory() as db:
        result = await db.execute(scope_select(select(User.name, User.phone), User).where(User.id == faculty_id))
        row = result.first()
        if not row:
            return None, None
        return row.name, row.phone


async def send_faculty_pin(
    faculty_id: str,
    pin: str,
    expires_at: datetime | str | None,
    faculty_name: str | None = None,
    phone: str | None = None,
) -> dict:
    """Deliver a faculty PIN via WhatsApp individual chat.

    Loads the faculty's contact info from `users` unless name/phone are passed
    in. Never logs the plaintext PIN or the full phone number.

    Returns: {"delivered": bool, "reason": str | None, "masked_phone": str | None}
      reason is one of: "disabled", "faculty_not_found", "no_phone_on_file",
      "invalid_phone", "gateway_error" (None on success).
    """
    if not (settings.OPENWA_ENABLED and settings.PIN_WHATSAPP_ENABLED):
        logger.debug("PIN WhatsApp delivery disabled — skipping for %s", faculty_id)
        return {"delivered": False, "reason": "disabled", "masked_phone": None}

    if faculty_name is None or phone is None:
        loaded_name, loaded_phone = await _get_faculty_contact(faculty_id)
        faculty_name = faculty_name or loaded_name
        phone = phone if phone is not None else loaded_phone

    if faculty_name is None and phone is None:
        logger.warning("PIN WhatsApp delivery failed for %s: faculty_not_found", faculty_id)
        return {"delivered": False, "reason": "faculty_not_found", "masked_phone": None}

    if not phone:
        logger.warning("PIN WhatsApp delivery failed for %s: no_phone_on_file", faculty_id)
        return {"delivered": False, "reason": "no_phone_on_file", "masked_phone": None}

    jid = phone_to_jid(phone)
    if not jid:
        logger.warning(
            "PIN WhatsApp delivery failed for %s: invalid_phone (%s)",
            faculty_id,
            _mask_phone(phone),
        )
        return {
            "delivered": False,
            "reason": "invalid_phone",
            "masked_phone": _mask_phone(phone),
        }

    message = format_pin_message(faculty_name or "Faculty", pin, expires_at)
    result = await send_text(jid, message)

    if result is None:
        logger.error(
            "PIN WhatsApp delivery failed for %s: gateway_error (jid=%s)",
            faculty_id,
            _mask_phone(phone),
        )
        return {
            "delivered": False,
            "reason": "gateway_error",
            "masked_phone": _mask_phone(phone),
        }

    logger.info("PIN delivered via WhatsApp to %s (faculty=%s)", _mask_phone(phone), faculty_id)
    return {"delivered": True, "reason": None, "masked_phone": _mask_phone(phone)}
