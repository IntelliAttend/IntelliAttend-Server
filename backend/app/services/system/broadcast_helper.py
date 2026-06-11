"""
Broadcast Helper — standardized ATTENDANCE_MARKED WebSocket payload builder.

Every attendance source (QR scan, board RFID, faculty manual) converges
on the same broadcast payload. This helper ensures:

  1. student_email is always resolved (the board's seat-map key)
  2. All field names are consistent (snake_case)
  3. A single place to change the broadcast format
"""

import logging
from datetime import UTC, datetime
from typing import Any

from app.core.firebase import db

logger = logging.getLogger(__name__)

_EMAIL_CACHE: dict[str, str | None] = {}


async def resolve_student_email(student_id: str) -> str:
    """Resolve any student identifier to a normalized email.

    The SmartBoard's seat map is keyed by email (lowercased, trimmed).
    If student_id is already an email, use it directly.
    Otherwise look up the student's email from Firestore.

    Results are cached briefly to avoid repeated Firestore reads
    for the same student within a session.
    """
    lower_id = student_id.strip().lower()
    if "@" in lower_id:
        return lower_id

    cached = _EMAIL_CACHE.get(lower_id)
    if cached is not None:
        return cached

    email = student_id
    try:
        user_doc = await db.collection("users").document(student_id).get()
        if user_doc.exists:
            email = user_doc.to_dict().get("email", student_id)
        else:
            stud_doc = await db.collection("students").document(student_id).get()
            if stud_doc.exists:
                email = stud_doc.to_dict().get("email", student_id)
        _EMAIL_CACHE[lower_id] = email
    except Exception as e:
        logger.warning("Failed to resolve email for %s: %s", student_id, e)

    return (email or student_id).strip().lower()


def build_broadcast_payload(
    student_id: str,
    student_email: str,
    status: str,
    trust_score: int,
    student_name: str | None = None,
    marked_by: str = "qr_scan",
) -> dict[str, Any]:
    """Build a standardized ATTENDANCE_MARKED payload.

    All fields are snake_case. The board should read student_email for
    seat-map lookup and may fall back to student_id for backward compat.
    """
    return {
        "type": "ATTENDANCE_MARKED",
        "student_id": student_id,
        "student_email": student_email,
        "student_name": student_name or "",
        "status": status.upper() if status else "PRESENT",
        "trust_score": trust_score,
        "marked_by": marked_by,
        "recorded_at": datetime.now(UTC).isoformat(),
    }


def build_full_state_sync_payload(
    session_id: str,
    total_present: int,
    total_students: int,
    present_students: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a standardized full_state_sync payload."""
    return {
        "type": "full_state_sync",
        "session_id": session_id,
        "total_present": total_present,
        "total_students": total_students,
        "present_students": present_students,
    }
