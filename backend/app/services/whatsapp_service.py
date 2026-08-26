"""
WhatsApp Service — Sends attendance reports to class WhatsApp groups via OpenWA.

Requires a self-hosted OpenWA gateway (https://github.com/rmyndharis/OpenWA).
Set OPENWA_ENABLED=True and configure OPENWA_API_URL / OPENWA_API_KEY / OPENWA_SESSION_ID.
"""

import logging
from datetime import UTC, datetime

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

OPENWA_HEADERS = {
    "Content-Type": "application/json",
}


def _api_url() -> str:
    return settings.OPENWA_API_URL.rstrip("/")


def _auth_headers() -> dict:
    return {**OPENWA_HEADERS, "X-API-Key": settings.OPENWA_API_KEY}


# ── Low-level OpenWA wrappers ────────────────────────────────────────


async def send_text(chat_id: str, text: str) -> dict | None:
    """Send a plain-text message to a WhatsApp chat (group or individual).

    Returns the OpenWA response dict on success, None on failure.
    """
    if not settings.OPENWA_ENABLED:
        logger.debug("WhatsApp disabled — skipping send to %s", chat_id)
        return None

    url = f"{_api_url()}/api/sessions/{settings.OPENWA_SESSION_ID}/messages/send-text"
    payload = {"chatId": chat_id, "text": text}

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json=payload, headers=_auth_headers())
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as exc:
        logger.error(
            "OpenWA HTTP %s sending to %s: %s",
            exc.response.status_code,
            chat_id,
            exc.response.text[:300],
        )
        return None
    except Exception as exc:
        logger.error("OpenWA send failed for %s: %s", chat_id, exc)
        return None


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
            return resp.json()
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
            return resp.json()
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
        date_str = datetime.now(UTC).strftime("%d %b %Y")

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
