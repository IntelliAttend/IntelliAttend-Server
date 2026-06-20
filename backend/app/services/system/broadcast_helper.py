"""
Broadcast Helper — standardized WebSocket event payload builders.

Every attendance source converges on the same event format.
Events are categorised by destination room type:

  section:*     → lifecycle announcements (session_preparing, attendance_open, etc.)
  attendance:*  → live monitoring (student_verified, count_update, attendance_updated)
  user:*        → private student notifications (attendance_success, attendance_rejected)
  faculty:*     → private faculty notifications (smartboard_disconnected, export_ready)
"""

import logging
from datetime import UTC, datetime
from typing import Any


logger = logging.getLogger(__name__)

_EMAIL_CACHE: dict[str, str | None] = {}


async def resolve_student_email(student_id: str) -> str:
    """Resolve a student ID to email.
    Falls back to student_id if lookup fails.
    """
    if student_id in _EMAIL_CACHE:
        return _EMAIL_CACHE[student_id] or student_id

    try:
        from app.repositories.user_repository import UserRepository
        repo = UserRepository()
        user = await repo.get_by_id(student_id)
        email = (user.get("email") or student_id) if user else student_id
        _EMAIL_CACHE[student_id] = email
        return email
    except Exception:
        _EMAIL_CACHE[student_id] = None
        return student_id


def clear_email_cache():
    _EMAIL_CACHE.clear()


def build_student_verified_payload(
    student_id: str,
    student_name: str = "",
    source: str = "qr",
) -> dict[str, Any]:
    return {
        "event": "student_verified",
        "roll": student_id,
        "name": student_name,
        "source": source,
    }


def build_attendance_updated_payload(
    student_id: str,
    student_name: str = "",
    source: str = "manual",
) -> dict[str, Any]:
    return {
        "event": "attendance_updated",
        "roll": student_id,
        "name": student_name,
        "source": source,
    }


def build_count_update_payload(
    present: int,
    absent: int,
    pending: int,
) -> dict[str, Any]:
    return {
        "event": "count_update",
        "present": present,
        "absent": absent,
        "pending": pending,
    }


def build_attendance_success_payload() -> dict[str, Any]:
    return {"event": "attendance_success"}


def build_attendance_rejected_payload(reason: str) -> dict[str, Any]:
    return {"event": "attendance_rejected", "reason": reason}


def build_section_event(event: str, **kwargs) -> dict[str, Any]:
    payload = {"event": event}
    payload.update(kwargs)
    return payload


def build_session_state_payload(
    status: str,
    smartboard: str = "offline",
    session_id: str = "",
) -> dict[str, Any]:
    return {
        "event": "session_state",
        "status": status,
        "smartboard": smartboard,
        "session_id": session_id,
        "timestamp": datetime.now(UTC).isoformat(),
    }


def build_smartboard_disconnected_payload() -> dict[str, Any]:
    return {"event": "smartboard_disconnected"}


def build_export_ready_payload(session_id: str) -> dict[str, Any]:
    return {"event": "export_ready", "session_id": session_id}


# ── Deprecated backward-compat aliases ────────────────────────────────

def build_broadcast_payload(
    student_id: str,
    student_email: str,
    status: str,
    trust_score: int,
    student_name: str | None = None,
    marked_by: str = "qr_scan",
) -> dict[str, Any]:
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
    return {
        "type": "full_state_sync",
        "session_id": session_id,
        "total_present": total_present,
        "total_students": total_students,
        "present_students": present_students,
    }
