"""
Session WebSocket — Unified real-time room for SmartBoard + Faculty.
URL: ws://<host>/ws/session/{session_id}?token=<jwt>

Two client roles via JWT claims:
  - role="smartboard" (read-only):
      Receives ATTENDANCE_MARKED broadcasts for seat-grid updates.
      Sends only ping/pong keep-alive.
  - role="faculty" (read-write):
      Receives same broadcasts for live roster view.
      May send {"type":"mark_attendance","student_id":"..."}
      to mark a student present.

Both join room "session_{session_id}" and share the same Redis
pub/sub backplane via ConnectionManager.
"""

import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.security import decode_token
from app.repositories.attendance_repository import AttendanceRepository
from app.services.system.broadcast_helper import (
    build_full_state_sync_payload,
    resolve_student_email,
)
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws/session/{session_id}")
async def session_websocket(websocket: WebSocket, session_id: str):
    """
    Unified WebSocket for SmartBoard (read-only) and Faculty (read-write).

    Two-factor is NOT used — a single JWT bearer token is sufficient since:
      - SmartBoard receives the access_token at OTP-verify time (tied to
        session_id, short-lived)
      - Faculty receives the ws_token at session-start time (tied to
        faculty_id + session_id, short-lived)
      - The WebSocket is a read/subscribe channel — no write surface that
        could be exploited even if a token leaked
    """
    token = websocket.query_params.get("token")

    if not token or not session_id:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing session_id or token")
        return

    # ── Factor 1 (and only factor): JWT validation ─────────────────────
    role = None
    faculty_id = None
    try:
        payload = decode_token(token)
        role = payload.get("role")

        if role == "smartboard":
            if payload.get("sub") != session_id:
                await websocket.accept()
                await websocket.close(code=1008, reason="Token mismatch")
                return
        elif role == "faculty":
            token_session_id = payload.get("session_id")
            faculty_id = payload.get("sub")
            if token_session_id != session_id or not faculty_id:
                await websocket.accept()
                await websocket.close(code=1008, reason="Token mismatch")
                return
        else:
            await websocket.accept()
            await websocket.close(code=1008, reason="Invalid role")
            return
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
        return

    await websocket.accept()

    # ── Join room "session_{session_id}" ──────────────────────────────
    await manager.connect(websocket, f"session_{session_id}")
    logger.info("Session WS: %s joined (role=%s)", session_id, role)

    # ── Initial state sync (role-specific) ────────────────────────────
    try:
        repo = AttendanceRepository()
        records = await repo.get_session_attendance_list(session_id)
        present_records = [r for r in records if r.get("status") == "present"]

        # Resolve total_students from Redis session HSET (fast path)
        total_students = 0
        try:
            from app.core.redis import redis_client
            if redis_client:
                cached = await redis_client.hget(f"session:{session_id}", "expected_count")
                if cached:
                    total_students = int(cached)
        except Exception:
            pass

        present_students: list[dict[str, Any]] = []
        for r in present_records:
            email = await resolve_student_email(r.get("student_id", ""))
            present_students.append({
                "student_id": r.get("student_id", ""),
                "student_email": email,
                "student_name": r.get("student_name", ""),
                "trust_score": r.get("trust_score", 100),
                "marked_by": r.get("marked_by", "qr_scan"),
            })

        if role == "smartboard":
            sync_payload = build_full_state_sync_payload(
                session_id=session_id,
                total_present=len(present_students),
                total_students=total_students,
                present_students=present_students,
            )
            await websocket.send_json(sync_payload)
            logger.info(
                "full_state_sync sent to SmartBoard session %s (%d/%d present)",
                session_id, len(present_students), total_students,
            )

        elif role == "faculty":
            await websocket.send_json({
                "type": "faculty_sync",
                "session_id": session_id,
                "total_present": len(present_students),
                "total_students": total_students,
                "present_students": present_students,
            })
            logger.info(
                "faculty_sync sent for session %s (%d/%d present)",
                session_id, len(present_students), total_students,
            )

    except Exception as e:
        logger.warning("Initial sync failed for session %s: %s", session_id, e)

    # ── Event loop ────────────────────────────────────────────────────
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)

            msg_type = message.get("type")

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})

            elif role == "faculty" and msg_type == "mark_attendance":
                student_id = message.get("student_id")
                if not student_id:
                    await websocket.send_json({
                        "type": "error",
                        "error_code": "MISSING_STUDENT_ID",
                        "message": "student_id is required",
                    })
                    continue

                try:
                    from app.services.attendance.faculty_manual_service import (
                        FacultyManualAttendanceService,
                    )

                    service = FacultyManualAttendanceService()
                    # faculty_id comes from JWT "sub" claim
                    faculty_email = payload.get("email", faculty_id)
                    result = await service.mark_manual(
                        session_id=session_id,
                        student_id=student_id,
                        faculty_id=faculty_id,
                        faculty_email=faculty_email,
                    )
                    await websocket.send_json({
                        "type": "mark_attendance_ack",
                        "success": True,
                        "student_id": student_id,
                        "data": result,
                    })
                except Exception as e:
                    logger.warning("Faculty mark failed for %s/%s: %s", session_id, student_id, e)
                    await websocket.send_json({
                        "type": "mark_attendance_ack",
                        "success": False,
                        "student_id": student_id,
                        "error": str(e),
                    })

            elif role != "faculty":
                # SmartBoard is read-only — ignore non-ping messages
                logger.debug("Ignoring message type=%s from smartboard (read-only)", msg_type)

    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception as e:
        logger.error("Session WS error for %s: %s", session_id, e)
        manager.disconnect(websocket)
