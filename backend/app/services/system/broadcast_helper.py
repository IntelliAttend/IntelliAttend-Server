"""
Broadcast Helper — standardized WebSocket event payload builders.

Every attendance source converges on the same event format.
Events are categorised by destination room type:

  section:*     → lifecycle announcements (session_preparing, attendance_open, etc.)
  attendance:*  → live monitoring (student_verified, count_update, attendance_updated)
  user:*        → private student notifications (attendance_success, attendance_rejected)
  faculty:*     → private faculty notifications (smartboard_disconnected, export_ready)
"""

import json
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)

_EMAIL_CACHE: dict[str, str | None] = {}


def _event_payload(event_name: str, **kwargs) -> dict[str, Any]:
    """Build a payload that works with both current client parsers.

    Some IntelliAttend clients read `type`; others still read `event`.
    During the migration, every live event must carry both fields with the
    same value so no actor silently ignores a valid update.

    Every payload now carries an ``event_id`` for client-side dedup on
    reconnect (previously only notification payloads had one).
    """
    payload = {"type": event_name, "event": event_name, "event_id": str(uuid4())}
    payload.update(kwargs)
    return payload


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
        email = (getattr(user, "email", None) or student_id) if user else student_id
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
    status: str = "PRESENT",
) -> dict[str, Any]:
    return _event_payload(
        "student_verified",
        student_id=student_id,
        roll=student_id,
        student_name=student_name,
        name=student_name,
        status=status,
        marked_by="manual_faculty" if source.startswith("manual") else "qr_scan",
        source=source,
        recorded_at=datetime.now(UTC).isoformat(),
    )


def build_attendance_updated_payload(
    student_id: str,
    student_name: str = "",
    source: str = "manual",
) -> dict[str, Any]:
    return build_student_verified_payload(
        student_id=student_id,
        student_name=student_name,
        source=source,
    )


def build_count_update_payload(
    present: int,
    absent: int,
    pending: int,
) -> dict[str, Any]:
    return _event_payload(
        "attendance_updated",
        present=present,
        absent=absent,
        pending=pending,
    )


async def build_live_count_update_payload(session_id: str) -> dict[str, Any]:
    """Build live count update from Redis counters.

    This keeps SmartBoard and Faculty from receiving placeholder zero counts
    after a successful mark.
    """
    present = 0
    total = 0
    try:
        from app.core.redis import redis_client

        if redis_client:
            present_raw = await redis_client.get(f"present_count:{session_id}")
            if present_raw:
                present = int(
                    present_raw.decode() if isinstance(present_raw, bytes) else present_raw
                )

            expected_raw = await redis_client.hget(f"session:{session_id}", "expected_count")  # type: ignore
            if expected_raw:
                total = int(
                    expected_raw.decode() if isinstance(expected_raw, bytes) else expected_raw
                )

            if total <= 0:
                cached = await redis_client.get(f"active_session:{session_id}")
                if cached:
                    data = json.loads(cached.decode() if isinstance(cached, bytes) else cached)
                    total = int(data.get("expected_count") or data.get("total_students") or 0)
                    present = max(present, int(data.get("present_count") or 0))
    except Exception as exc:
        logger.warning("Failed to build live count update for %s: %s", session_id, exc)

    absent = max(total - present, 0) if total else 0
    return build_count_update_payload(present=present, absent=absent, pending=0)


def build_attendance_success_payload() -> dict[str, Any]:
    return _event_payload("attendance_success")


def build_attendance_rejected_payload(reason: str) -> dict[str, Any]:
    return _event_payload("attendance_rejected", reason=reason)


def build_section_event(event: str, **kwargs) -> dict[str, Any]:
    student_event = {
        "session_preparing": "SESSION_PREPARING",
        "session_igniting": "SESSION_IGNITING",
        "attendance_open": "SESSION_ACTIVE",
        "session_activated": "SESSION_ACTIVE",
        "attendance_closed": "SESSION_ENDED",
        "session_ended": "SESSION_ENDED",
    }.get(event, event)
    return _event_payload(student_event, **kwargs)


def build_session_state_payload(
    status: str,
    smartboard: str = "offline",
    session_id: str = "",
) -> dict[str, Any]:
    return _event_payload(
        "session_state",
        status=status,
        smartboard=smartboard,
        session_id=session_id,
        timestamp=datetime.now(UTC).isoformat(),
    )


def build_smartboard_disconnected_payload() -> dict[str, Any]:
    return _event_payload("smartboard_disconnected")


def build_board_status_payload(
    board_id: str,
    status: str,
    session_id: str = "",
) -> dict[str, Any]:
    return _event_payload(
        "board_status",
        board_id=board_id,
        status=status,
        session_id=session_id,
        timestamp=datetime.now(UTC).isoformat(),
    )


def build_export_ready_payload(session_id: str) -> dict[str, Any]:
    return _event_payload("export_ready", session_id=session_id)


# ── Notification event payload (universal event contract) ─────────────


def build_notification_payload(
    event_id: str,
    notification_id: str,
    institution_id: str,
    version: int = 1,
    priority: str = "P3",
    notification_type: str = "broadcast",
    display_mode: str = "default",
    severity: int | None = None,
    title: str | None = None,
    body: str | None = None,
    requires_acknowledgement: bool = False,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a notification event using the universal event contract.

    Clients use event_id for dedup on reconnect.

    ``display_mode`` tells the rendering client how to show the alert:
      - full_screen  → Emergency: take over entire display, no other UI
      - overlay      → P1 / Alert: blur background card, block touch for N seconds, then dismiss
      - reminder     → P2 / Warning: dismissible gentle reminder card
      - default      → P3 / Info: notification panel entry only

    Optional ``data`` dict carries contextual metadata (session_id, course_name, …)
    for deep-linking into the relevant screen on tap.
    """
    payload: dict[str, Any] = {
        "notification_id": notification_id,
        "version": version,
        "priority": priority,
        "notification_type": notification_type,
        "display_mode": display_mode,
        "severity": severity,
        "title": title,
        "body": body,
        "requires_acknowledgement": requires_acknowledgement,
    }
    if data:
        payload["data"] = data

    return {
        "event_id": event_id,
        "event_type": "notification",
        "version": 1,
        "institution_id": institution_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "payload": payload,
    }


# ── System command payload ────────────────────────────────────────────


def build_system_command_payload(
    command_id: str,
    command: str,
    delay_seconds: int = 60,
    reason: str = "",
) -> dict[str, Any]:
    """Build a system_command event for SmartBoard power management.

    Commands:
      - shutdown: OS power-off after countdown
      - restart: OS reboot after countdown
      - cancel_shutdown: Abort a pending shutdown/restart
    """
    return {
        "type": "system_command",
        "command_id": command_id,
        "command": command,
        "delay_seconds": max(5, min(600, delay_seconds)),
        "reason": reason,
        "issued_at": datetime.now(UTC).isoformat(),
    }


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


def build_resource_ready_payload(
    resource_id: str,
    file_name: str,
    mime_type: str,
    presigned_url: str,
    scope: str = "faculty_private",
    session_id: str | None = None,
) -> dict[str, Any]:
    return _event_payload(
        "resource_ready",
        resource_id=resource_id,
        file_name=file_name,
        mime_type=mime_type,
        url=presigned_url,
        scope=scope,
        session_id=session_id,
        timestamp=datetime.now(UTC).isoformat(),
    )


def build_full_state_sync_payload(
    session_id: str,
    total_present: int,
    total_students: int,
    present_students: list[dict[str, Any]],
    state: str = "ACTIVE",
    version: int = 0,
) -> dict[str, Any]:
    return {
        "type": "full_state_sync",
        "session_id": session_id,
        "total_present": total_present,
        "total_students": total_students,
        "present_students": present_students,
        "roster": present_students,
        "state": state,
        "version": version,
    }


# ── Media push payload ────────────────────────────────────────────────


def build_media_push_payload(
    session_id: str,
    media_url: str,
    media_type: str,
    display_duration_seconds: int | None = None,
) -> dict[str, Any]:
    """Build a media_push event for SmartBoard full-screen display."""
    payload: dict[str, Any] = {
        "session_id": session_id,
        "media_url": media_url,
        "media_type": media_type,
    }
    if display_duration_seconds is not None:
        payload["display_duration_seconds"] = display_duration_seconds
    return _event_payload("media_push", **payload)


def build_media_clear_payload(session_id: str) -> dict[str, Any]:
    """Build a media_clear event to stop display on SmartBoards."""
    return _event_payload("media_clear", session_id=session_id)
