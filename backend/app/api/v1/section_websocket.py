"""
Section WebSocket — Student attendance-signal channel.
URL: ws://<host>/api/v1/websocket/section/{section_id}?token=<firebase_id_token>

Clients:
  - role="student" (read-only):
      Receives SESSION_IGNITING, SESSION_ACTIVE, SESSION_ENDED events.
      Sends state_request to recover missed events (late-arrival guard).
      Sends only ping/pong keep-alive.

All join room "section_{section_id}" and share the same Redis
pub/sub backplane via ConnectionManager.
"""

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from firebase_admin import auth as firebase_auth

from app.core.redis import redis_client
from app.repositories.user_repository import UserRepository
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/websocket/section/{section_id}")
async def section_websocket(websocket: WebSocket, section_id: str):
    """
    Student attendance-signal channel scoped to a section.

    Students connect with their Firebase ID token. The server verifies
    they belong to the requested section. Events flow one-way (server→client).
    """
    token = websocket.query_params.get("token")
    if not token or not section_id:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing section_id or token")
        return

    role = None
    student_section = None
    try:
        decoded = firebase_auth.verify_id_token(token)
        uid = decoded.get("uid", "")
        user_repo = UserRepository()
        user_doc = await user_repo.get_by_firebase_uid(uid)
        if not user_doc:
            await websocket.accept()
            await websocket.close(code=1008, reason="User not found")
            return

        role = user_doc.get("role", "")
        student_section = user_doc.get("section_id", "")

        if role != "student":
            await websocket.accept()
            await websocket.close(code=1008, reason="Only students can connect to section rooms")
            return

        if student_section != section_id:
            await websocket.accept()
            await websocket.close(code=1008, reason="Section mismatch")
            return
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
        return

    await websocket.accept()
    room_id = f"section_{section_id}"
    await manager.connect(websocket, room_id)
    logger.info("Section WS: student joined section=%s (uid=%s)", section_id, uid)

    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            msg_type = message.get("type")

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})

            elif msg_type == "state_request":
                logger.debug("Section WS: state_request from %s for section=%s", uid, section_id)
                await _send_current_session_state(websocket, section_id)

    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception as e:
        logger.error("Section WS error for section=%s: %s", section_id, e)
        manager.disconnect(websocket)


async def _send_current_session_state(websocket: WebSocket, section_id: str) -> None:
    """Reply to a student's state_request with the current session state.

    Fast path: Redis cache (key set by SessionService on create/verify).
    Fallback path: Firestore ActiveSessions collection (covers Redis TTL expiry
    when a session runs longer than the cache window).
    """
    # ── Fast path: Redis ──────────────────────────────────────────────
    if redis_client:
        try:
            session_state = await redis_client.get(f"session:state:{section_id}")
            if session_state:
                payload = json.loads(session_state)
                payload["event"] = "STATE_RECOVERED"
                await websocket.send_json(payload)
                logger.debug(
                    "Section WS: sent recovered state for section=%s: %s",
                    section_id, payload.get("status"),
                )
                return
        except Exception as e:
            logger.warning("Section WS: Redis state lookup failed: %s", e)

    # ── Fallback: Firestore ActiveSessions ────────────────────────────
    try:
        from google.cloud.firestore import FieldFilter
        from app.core.firebase import db

        active_query = (
            db.collection("ActiveSessions")
            .where(filter=FieldFilter("section_id", "==", section_id))
            .where(filter=FieldFilter("status", "==", "active"))
            .limit(1)
        )
        async for doc in active_query.stream():
            data = doc.to_dict()
            recovered = {
                "event": "STATE_RECOVERED",
                "session_id": doc.id,
                "status": "active",
                "section_id": section_id,
                "subject_id": data.get("subject_id"),
                "faculty_id": data.get("faculty_id"),
                "faculty_name": data.get("faculty_name"),
                "classroom_id": data.get("room_id"),
            }
            await websocket.send_json(recovered)
            logger.debug(
                "Section WS: recovered active session from Firestore for section=%s",
                section_id,
            )
            return

        async for doc in (
            db.collection("ActiveSessions")
            .where(filter=FieldFilter("section_id", "==", section_id))
            .where(filter=FieldFilter("status", "==", "igniting"))
            .limit(1)
            .stream()
        ):
            data = doc.to_dict()
            recovered = {
                "event": "STATE_RECOVERED",
                "session_id": doc.id,
                "status": "igniting",
                "section_id": section_id,
                "subject_id": data.get("subject_id"),
                "faculty_id": data.get("faculty_id"),
            }
            await websocket.send_json(recovered)
            return
    except Exception as e:
        logger.warning("Section WS: Firestore fallback failed for section=%s: %s", section_id, e)

    await websocket.send_json({"event": "NO_ACTIVE_SESSION"})


async def broadcast_to_section(section_id: str, payload: dict) -> None:
    """Broadcast a session event to all students in a section room."""
    room_id = f"section_{section_id}"
    message = json.dumps(payload)
    try:
        if redis_client:
            from app.services.system.websocket_manager import ROOM_PUBSUB_PREFIX
            await redis_client.publish(f"{ROOM_PUBSUB_PREFIX}{room_id}", message)
            return
    except Exception:
        logger.debug("Redis backplane unavailable for section broadcast, falling back to local")

    await manager._local_broadcast_to_room(room_id, message)


async def broadcast_event_to_section(section_id: str, event: str, data: dict | None = None) -> None:
    """Convenience wrapper to broadcast a typed event to a section."""
    payload = {"event": event}
    if data:
        payload["data"] = data
    await broadcast_to_section(section_id, payload)
