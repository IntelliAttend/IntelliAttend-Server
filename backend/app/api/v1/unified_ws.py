"""
Unified WebSocket — single endpoint for all IntelliAttend clients.

  URL: wss://api.intelliattend.com/ws

  Query params:
    token       — Firebase ID token (all roles) or platform JWT (backward compat)
    token_type  — "firebase" (default) or "jwt"
    session_id  — optional for faculty/board, required for smartboard via JWT

Auth (Firebase path — primary for all clients):
  Firebase Admin SDK verifies the ID token → looks up user doc → role determines rooms.

Auth (JWT path — backward compat):
  Platform JWT with role claim → used by legacy clients.

Access Matrix:
  Student    → section:{code} (lifecycle events) + user:{id} (private)
  Faculty    → faculty:{id} (private) + attendance:{sid} (RW monitoring, auto-joined)
  Board      → attendance:{sid} (RO monitoring) + board:{id} (private notifications)
  SmartBoard → attendance:{sid} (RO monitoring, JWT path) + board:{id} (private notifications)
  Admin      → admin_heatmap (global campus telemetry)
"""

import json
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.constants import UserRole
from app.core.security import decode_token
from app.repositories.attendance_repository import AttendanceRepository
from app.repositories.user_repository import UserRepository
from app.services.system.broadcast_helper import (
    build_full_state_sync_payload,
    build_session_state_payload,
    resolve_student_email,
)
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/api/v1/websocket/section/{section_id}")
async def legacy_section_websocket(websocket: WebSocket, section_id: str):
    """Legacy endpoint: /api/v1/websocket/section/{section_id} (student-only).

    Old mobile clients connect here instead of /ws. Delegates to the unified
    student flow: verifies Firebase token, joins section + user rooms.
    """
    token = websocket.query_params.get("token")
    if not token:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing token")
        logger.warning("WS(legacy) AUTH FAILED: missing token")
        return

    try:
        from firebase_admin import auth as firebase_auth
        decoded = firebase_auth.verify_id_token(token)
        uid = decoded.get("uid", "")
        user_repo = UserRepository()
        user_doc = await user_repo.get_user_by_firebase_uid(uid)
        if not user_doc:
            await manager.connect(websocket)
            await websocket.close(code=1008, reason="User not found")
            logger.warning("WS(legacy) AUTH FAILED: user not found uid=%s", uid)
            return

        role = user_doc.role if hasattr(user_doc, "role") else ""
        user_id = user_doc.id if hasattr(user_doc, "id") else uid

        if role != "student":
            await manager.connect(websocket)
            await websocket.close(code=1008, reason=f"Invalid role: {role}")
            logger.warning("WS(legacy) AUTH FAILED: invalid role=%s for section=%s", role, section_id)
            return

        await manager.connect(websocket)
        manager.join_room(websocket, f"section:{section_id}")
        manager.join_room(websocket, f"user:{user_id}")
        logger.info("WS JOINED ROOM: student=%s room=section:%s mode=legacy", user_id, section_id)
        await _send_current_session_state(websocket, section_id)

    except Exception as e:
        try:
            await websocket.accept()
        except Exception:
            pass
        await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
        logger.warning("WS(legacy) AUTH FAILED: %s", str(e))
        return

    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            if message.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
            elif message.get("type") == "state_request":
                await _send_current_session_state(websocket, section_id)
    except WebSocketDisconnect:
        logger.info("WS DISCONNECT: user=%s role=student mode=legacy", user_id)
        manager.disconnect(websocket)
    except Exception as e:
        logger.error("WS(legacy) error for %s: %s", user_id, e)
        logger.info("WS DISCONNECT: user=%s role=student mode=legacy (error)", user_id)
        manager.disconnect(websocket)


@router.websocket("/ws")
async def unified_websocket(websocket: WebSocket):
    ticket = websocket.query_params.get("ticket")
    token = websocket.query_params.get("token")
    token_type = websocket.query_params.get("token_type", "firebase")
    query_session_id = websocket.query_params.get("session_id")

    role = None
    user_id = None
    section_id = None
    faculty_id = None

    # ── Ticket auth (short-lived, from POST /api/v1/board/websocket/ticket) ──
    if ticket:
        try:
            from app.core.redis import redis_client as ws_redis
            if ws_redis:
                raw = await ws_redis.get(f"ws_ticket:{ticket}")
                if raw:
                    ticket_data = json.loads(raw)
                    role = ticket_data.get("role", "board")
                    user_id = ticket_data.get("user_id", "")
                    sess = ticket_data.get("session_id", "")
                    if sess:
                        query_session_id = sess
                    await ws_redis.delete(f"ws_ticket:{ticket}")
                    logger.info("WS AUTH OK via ticket: user=%s role=%s", user_id, role)
                else:
                    await websocket.accept()
                    await websocket.close(code=1008, reason="Invalid or expired ticket")
                    logger.warning("WS AUTH FAILED: invalid ticket")
                    return
            else:
                await websocket.accept()
                await websocket.close(code=1008, reason="Ticket auth unavailable")
                logger.warning("WS AUTH FAILED: Redis unavailable for ticket")
                return
        except Exception as e:
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Ticket auth error: {str(e)}")
            logger.warning("WS AUTH FAILED: ticket error: %s", e)
            return
    elif token:
        try:
            if token_type == "firebase":
                from firebase_admin import auth as firebase_auth
                decoded = firebase_auth.verify_id_token(token)
                uid = decoded.get("uid", "")
                user_repo = UserRepository()
                user_doc = await user_repo.get_user_by_firebase_uid(uid)
                if not user_doc:
                    await websocket.accept()
                    await websocket.close(code=1008, reason="User not found")
                    logger.warning("WS AUTH FAILED: user not found uid=%s", uid)
                    return

                role = user_doc.role or ""
                user_id = user_doc.id or uid
                section_id = getattr(user_doc, "section_id", "")

                if role == "faculty":
                    faculty_id = user_doc.id or uid

                if role == "student" and not section_id:
                    await websocket.accept()
                    await websocket.close(code=1008, reason="Student has no section assigned")
                    logger.warning("WS AUTH FAILED: student=%s no section", user_id)
                    return

            else:
                payload = decode_token(token)
                role = payload.get("role")
                user_id = payload.get("sub")

                if role == "smartboard":
                    if not query_session_id:
                        await websocket.accept()
                        await websocket.close(code=1008, reason="session_id required for smartboard")
                        logger.warning("WS AUTH FAILED: smartboard missing session_id")
                        return
                    if payload.get("sub") != query_session_id:
                        await websocket.accept()
                        await websocket.close(code=1008, reason="Token mismatch")
                        logger.warning("WS AUTH FAILED: token mismatch sub=%s", payload.get("sub"))
                        return
                elif role == "faculty":
                    faculty_id = user_id
                elif role not in ("admin", "super_admin"):
                    await websocket.accept()
                    await websocket.close(code=1008, reason=f"Invalid role: {role}")
                    logger.warning("WS AUTH FAILED: invalid role=%s", role)
                    return
        except Exception as e:
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
            logger.warning("WS AUTH FAILED: %s", str(e))
            return
    else:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing token or ticket")
        logger.warning("WS AUTH FAILED: missing token or ticket")
        return

    # ── Auth succeeded ────────────────────────────────────────────────
    logger.info("WS AUTH OK: user=%s role=%s", user_id, role)

    # ── Accept and assign rooms ───────────────────────────────────────
    await manager.connect(websocket)

    if role == "student":
        manager.join_room(websocket, f"section:{section_id}")
        manager.join_room(websocket, f"user:{user_id}")
        logger.info("WS JOINED ROOM: student=%s room=section:%s", user_id, section_id)
        await _send_current_session_state(websocket, section_id)

    elif role == "faculty":
        manager.join_room(websocket, f"faculty:{faculty_id}")
        logger.info("WS JOINED ROOM: faculty=%s room=faculty:%s", faculty_id, faculty_id)

        session_id = query_session_id or await _resolve_faculty_session(faculty_id)
        if session_id:
            manager.join_room(websocket, f"attendance:{session_id}")
            logger.info("WS JOINED ROOM: faculty=%s room=attendance:%s", faculty_id, session_id)
            await _send_faculty_sync(websocket, session_id)
        else:
            await websocket.send_json(
                build_session_state_payload(status="PREPARING", smartboard="offline")
            )

    elif role in ("smartboard", "board"):
        if query_session_id:
            manager.join_room(websocket, f"attendance:{query_session_id}")
            logger.info("WS JOINED ROOM: board=%s room=attendance:%s", user_id, query_session_id)

            board_id = None
            try:
                from app.core.redis import redis_client as ws_redis
                if ws_redis:
                    auth_raw = await ws_redis.get(f"session_auth:{query_session_id}")
                    if auth_raw:
                        auth_data = json.loads(auth_raw)
                        board_id = auth_data.get("smartboard_id")
            except Exception:
                logger.warning("Failed to look up board_id for session=%s", query_session_id)

            board_room_id = board_id or user_id
            manager.join_room(websocket, f"board:{board_room_id}")
            if board_id:
                manager.join_room(websocket, f"board:{user_id}")
                logger.info("WS JOINED ROOM: board=%s rooms=board:%s + board:%s", user_id, board_id, user_id)
            else:
                logger.info("WS JOINED ROOM: board=%s room=board:%s (fallback)", user_id, user_id)

            await _send_board_sync(websocket, query_session_id)

    elif role in ("admin", "super_admin"):
        manager.join_global(websocket, "admin_heatmap")
        logger.info("WS JOINED ROOM: admin=%s room=admin_heatmap", user_id)

    # ── Event loop ────────────────────────────────────────────────────
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            msg_type = message.get("type")

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})

            elif msg_type == "join_session" and role == "faculty":
                join_session_id = message.get("session_id")
                if join_session_id:
                    manager.join_room(websocket, f"attendance:{join_session_id}")
                    logger.info("WS JOINED ROOM (late): faculty=%s room=attendance:%s", faculty_id, join_session_id)
                    await _send_faculty_sync(websocket, join_session_id)

            elif msg_type == "mark_attendance" and role == "faculty":
                student_id = message.get("student_id")
                if not student_id:
                    await websocket.send_json({
                        "type": "mark_attendance_ack",
                        "success": False,
                        "error": "MISSING_STUDENT_ID",
                    })
                    continue

                try:
                    from app.services.attendance.faculty_manual_service import (
                        FacultyManualAttendanceService,
                    )
                    service = FacultyManualAttendanceService()
                    faculty_email = message.get("faculty_email", faculty_id)
                    result = await service.mark_manual(
                        session_id=query_session_id or message.get("session_id", ""),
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
                    logger.warning("Faculty mark failed: %s", e)
                    await websocket.send_json({
                        "type": "mark_attendance_ack",
                        "success": False,
                        "student_id": student_id,
                        "error": str(e),
                    })

            elif msg_type == "state_request" and role == "student":
                logger.debug("WS: state_request from student %s", user_id)
                await _send_current_session_state(websocket, section_id)

            elif role in ("student", "smartboard", "board"):
                logger.debug("WS: ignoring message type=%s from %s (read-only)", msg_type, role)

    except WebSocketDisconnect:
        logger.info("WS DISCONNECT: user=%s role=%s", user_id, role)
        manager.disconnect(websocket)
    except Exception as e:
        logger.error("WS error for %s: %s", user_id, e)
        logger.info("WS DISCONNECT: user=%s role=%s (error)", user_id, role)
        manager.disconnect(websocket)


async def _resolve_faculty_session(faculty_id: str) -> str | None:
    """Find the most relevant active/preparing session for a faculty member.

    Scans the active_sessions SET in Redis and matches against faculty_id
    stored in the session hash.
    """
    try:
        from app.core.redis import redis_client
        if redis_client:
            active_ids = await redis_client.smembers("active_sessions:ids")
            for sid in active_ids:
                sid_str = sid.decode() if isinstance(sid, bytes) else sid
                session_data = await redis_client.hgetall(f"session:{sid_str}")
                if session_data:
                    raw = session_data.get(b"faculty_id") or session_data.get("faculty_id")
                    if raw:
                        fac_id_str = raw.decode() if isinstance(raw, bytes) else raw
                        if fac_id_str == faculty_id:
                            return sid_str
    except Exception:
        logger.debug("Redis active session lookup failed for faculty %s", faculty_id)

    return None


# ── State sync helpers ───────────────────────────────────────────────

async def _send_current_session_state(websocket: WebSocket, section_id: str) -> None:
    """Reply to a student's state_request with the current session state."""
    try:
        from app.core.redis import redis_client
        if redis_client:
            session_state = await redis_client.get(f"session:state:{section_id}")
            if session_state:
                payload = json.loads(session_state)
                payload["event"] = "STATE_RECOVERED"
                await websocket.send_json(payload)
                return
    except Exception:
        logger.debug("Redis state lookup failed for section %s", section_id)

    await websocket.send_json({"event": "NO_ACTIVE_SESSION"})


async def _send_faculty_sync(websocket: WebSocket, session_id: str) -> None:
    """Send initial attendance sync to a faculty client."""
    try:
        repo = AttendanceRepository()
        records = await repo.get_session_attendance_list(session_id)
        present_records = [r for r in records if r.get("status") == "present"]

        total_students = 0
        try:
            from app.core.redis import redis_client
            if redis_client:
                cached = await redis_client.hget(f"session:{session_id}", "expected_count")
                if cached:
                    total_students = int(cached)
        except Exception:
            pass

        present_students = []
        for r in present_records:
            email = await resolve_student_email(r.get("student_id", ""))
            present_students.append({
                "student_id": r.get("student_id", ""),
                "student_email": email,
                "student_name": r.get("student_name", ""),
                "trust_score": r.get("trust_score", 100),
                "marked_by": r.get("marked_by", "qr_scan"),
            })

        await websocket.send_json({
            "event": "faculty_sync",
            "session_id": session_id,
            "total_present": len(present_students),
            "total_students": total_students,
            "present_students": present_students,
        })
        logger.info("faculty_sync sent for session %s (%d/%d)", session_id, len(present_students), total_students)
    except Exception as e:
        logger.warning("Faculty sync failed for session %s: %s", session_id, e)


async def _send_board_sync(websocket: WebSocket, session_id: str) -> None:
    """Send full state sync to a SmartBoard client."""
    try:
        repo = AttendanceRepository()
        records = await repo.get_session_attendance_list(session_id)
        present_records = [r for r in records if r.get("status") == "present"]

        total_students = 0
        try:
            from app.core.redis import redis_client
            if redis_client:
                cached = await redis_client.hget(f"session:{session_id}", "expected_count")
                if cached:
                    total_students = int(cached)
        except Exception:
            pass

        present_students = []
        for r in present_records:
            email = await resolve_student_email(r.get("student_id", ""))
            present_students.append({
                "student_id": r.get("student_id", ""),
                "student_email": email,
                "student_name": r.get("student_name", ""),
                "trust_score": r.get("trust_score", 100),
                "marked_by": r.get("marked_by", "qr_scan"),
            })

        # Fetch authoritative session state + version
        from app.repositories.session_repository import SessionRepository
        session = await SessionRepository().find_one(id=session_id)
        state = session.status if session else "ACTIVE"
        version = session.version if session else 0

        sync_payload = build_full_state_sync_payload(
            session_id=session_id,
            total_present=len(present_students),
            total_students=total_students,
            present_students=present_students,
            state=state,
            version=version,
        )
        await websocket.send_json(sync_payload)
        logger.info("full_state_sync sent to board for session %s (%d present) state=%s v=%d",
                     session_id, len(present_students), state, version)
    except Exception as e:
        logger.warning("Board sync failed for session %s: %s", session_id, e)


@router.websocket("/api/v1/websocket/board/{board_id}")
async def board_websocket(websocket: WebSocket, board_id: str):
    """SmartBoard Flutter client connects here with ?ticket= from POST /api/v1/websocket/ticket."""
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing ticket")
        logger.warning("BOARD WS AUTH FAILED: board=%s missing ticket", board_id)
        return

    try:
        from app.core.redis import redis_client as ws_redis
        if not ws_redis:
            await websocket.accept()
            await websocket.close(code=1008, reason="Ticket auth unavailable")
            logger.warning("BOARD WS AUTH FAILED: board=%s Redis unavailable", board_id)
            return

        raw = await ws_redis.get(f"ws_ticket:{ticket}")
        if not raw:
            await websocket.accept()
            await websocket.close(code=1008, reason="Invalid or expired ticket")
            logger.warning("BOARD WS AUTH FAILED: board=%s invalid ticket", board_id)
            return

        ticket_data = json.loads(raw)
        role = ticket_data.get("role", "board")
        user_id = ticket_data.get("user_id", "")
        session_id = ticket_data.get("session_id", "")

        await ws_redis.delete(f"ws_ticket:{ticket}")

        if role not in ("board", "smartboard"):
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Invalid role: {role}")
            logger.warning("BOARD WS AUTH FAILED: board=%s role=%s", board_id, role)
            return

        logger.info("BOARD WS AUTH OK: board=%s user=%s role=%s", board_id, user_id, role)

        await manager.connect(websocket)
        manager.join_room(websocket, f"board:{board_id}")

        if session_id:
            manager.join_room(websocket, f"attendance:{session_id}")
            logger.info("BOARD WS JOINED: board=%s rooms=board:%s + attendance:%s", board_id, board_id, session_id)
            await _send_board_sync(websocket, session_id)
        else:
            # Auto-discover active session from Redis
            discovered_session = None
            try:
                raw = await ws_redis.get(f"board:session:{board_id}")
                if raw:
                    data = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
                    discovered_session = data.get("session_id")
                    session_status = data.get("status")
                    if discovered_session and session_status in ("active", "igniting"):
                        session_id = discovered_session
                        manager.join_room(websocket, f"attendance:{session_id}")
                        logger.info("BOARD WS AUTO-JOINED: board=%s attendance:%s", board_id, session_id)
                        await _send_board_sync(websocket, session_id)
            except Exception as e:
                logger.warning("BOARD WS auto-join failed for board=%s: %s", board_id, e)

            if not session_id:
                logger.info("BOARD WS JOINED: board=%s room=board:%s (no session)", board_id, board_id)
                await websocket.send_json({"type": "board_connected", "board_id": board_id})

        try:
            while True:
                data = await websocket.receive_text()
                message = json.loads(data)
                msg_type = message.get("type")

                if msg_type == "ping":
                    await websocket.send_json({"type": "pong"})

                elif msg_type == "join_session":
                    sid = message.get("session_id")
                    if sid:
                        manager.join_room(websocket, f"attendance:{sid}")
                        logger.info("BOARD WS JOINED SESSION: board=%s attendance:%s", board_id, sid)
                        await _send_board_sync(websocket, sid)

        except WebSocketDisconnect:
            logger.info("BOARD WS DISCONNECTED: board=%s", board_id)
        except Exception as e:
            logger.warning("BOARD WS ERROR: board=%s %s", board_id, e)
        finally:
            manager.disconnect(websocket)

    except Exception as e:
        logger.error("BOARD WS AUTH FAILED: board=%s error=%s", board_id, e)
        try:
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Auth error: {str(e)}")
        except Exception:
            pass
