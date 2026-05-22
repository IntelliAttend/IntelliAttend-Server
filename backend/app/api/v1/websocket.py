"""
WebSocket routes for real-time updates - Firestore version

Security: Uses the Ticket Pattern to avoid leaking JWTs in server logs.
Clients obtain a single-use 10-second ticket via REST (JWT in Authorization header),
then pass ?ticket= in the WebSocket URL. The ticket is deleted on first use.
"""

import json
import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.cloud.firestore import FieldFilter

from app.core.firebase import db
from app.core.redis import redis_client
from app.core.security import decode_token
from app.services.websocket_manager import manager

logger = logging.getLogger(__name__)

router = APIRouter()
security_scheme = HTTPBearer(auto_error=False)

TICKET_TTL_SECONDS = 10


async def _issue_ticket(jwt: str) -> str | None:
    """Validate JWT, issue a single-use ticket stored in Redis.

    Returns the ticket string (tkt_<hex>) or None if JWT is invalid.
    """
    try:
        payload = decode_token(jwt)
    except Exception:
        return None

    ticket = f"tkt_{secrets.token_hex(16)}"
    key = f"ticket:{ticket}"

    if redis_client:
        await redis_client.set(key, json.dumps(payload), ex=TICKET_TTL_SECONDS)

    return ticket


async def _consume_ticket(ticket: str) -> dict | None:
    """Validate and consume a single-use ticket.

    Reads from Redis, deletes immediately (single-use), returns the
    validated JWT payload or None if the ticket is missing/expired.
    """
    if not ticket or not redis_client:
        return None

    key = f"ticket:{ticket}"
    raw = await redis_client.getdel(key)
    if not raw:
        return None

    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None


@router.post("/ticket")
async def create_websocket_ticket(
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
):
    """REST endpoint: exchange a JWT (Authorization: Bearer) for a single-use
    WebSocket ticket. The ticket is valid for 10 seconds and is deleted upon
    first use, preventing JWT leakage in server access logs.

    Usage:
        POST /api/v1/websocket/ticket
        Authorization: Bearer <jwt>
        → {"ticket": "tkt_8f92a...", "expires_in": 10}

    Then open WebSocket with:
        wss://host/api/v1/websocket/session/{session_id}?ticket=tkt_8f92a...
    """
    if not credentials:
        raise HTTPException(status_code=401, detail="Missing Authorization header")

    ticket = await _issue_ticket(credentials.credentials)
    if not ticket:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    return {"ticket": ticket, "expires_in": TICKET_TTL_SECONDS}


async def _resolve_auth(websocket: WebSocket) -> dict | None:
    """Resolve authentication from ?ticket= query param.

    Returns the decoded JWT payload or None (caller must close the socket).
    """
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing ticket — obtain via POST /api/v1/websocket/ticket")
        return None

    payload = await _consume_ticket(ticket)
    if not payload:
        await websocket.accept()
        await websocket.close(code=1008, reason="Invalid or expired ticket")
        return None

    return payload


@router.websocket("/admin/heatmap")
async def websocket_admin_heatmap(websocket: WebSocket):
    """
    PRD 2.0: Dean/Admin Dashboard Telemetry.
    Broadcasts aggregated campus metrics every 3 seconds.

    Auth: ?ticket= obtained via POST /api/v1/websocket/ticket (JWT in header).
    """
    payload = await _resolve_auth(websocket)
    if not payload:
        return

    role = payload.get("role")
    if role not in ["admin", "super_admin"]:
        await websocket.accept()
        await websocket.close(code=1008, reason="Unauthorized: Insufficient privileges")
        return

    await manager.connect(websocket, global_channel="admin_heatmap")

    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)


@router.websocket("/session/{session_id}")
async def websocket_session_endpoint(websocket: WebSocket, session_id: str):
    """
    PRD 1.0: Faculty App / SmartBoard Live Updates.
    Subscribe to a specific session room for student scan events.

    Auth: ?ticket= obtained via POST /api/v1/websocket/ticket (JWT in header).
    """
    payload = await _resolve_auth(websocket)
    if not payload:
        return

    await manager.connect(websocket, room_id=f"session_{session_id}")

    # Full State Sync (Reconnection Recovery)
    attendance_count = await get_attendance_count(session_id)
    present_students = await get_present_students(session_id)

    await websocket.send_json({
        "type": "full_state_sync",
        "session_id": session_id,
        "total_present": attendance_count,
        "present_students": present_students,
        "message": "Connected and state synchronized",
    })

    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)


async def get_present_students(session_id: str) -> list[dict]:
    """Get all students marked as present in this session from student_attendance"""
    try:
        attendance_query = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("session_id", "==", session_id))
            .where(filter=FieldFilter("status", "==", "present"))
        )
        students = []
        async for doc in attendance_query.stream():
            data = doc.to_dict()
            students.append({
                "student_id": data.get("student_id"),
                "student_name": data.get("student_name", "Unknown Student"),
                "status": "PRESENT",
                "recorded_at": str(data.get("marked_at") or data.get("timestamp") or "")
            })
        return students
    except Exception as e:
        logger.error(f"Error getting present students: {e}")
        return []



async def get_attendance_count(session_id: str) -> int:
    """Get current attendance count for a session using efficient Firestore aggregation"""
    try:
        attendance_query = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("session_id", "==", session_id))
            .where(filter=FieldFilter("status", "==", "present"))
        )

        # Use aggregation query for performance (O(1) database cost)
        snapshot = await attendance_query.count().get()
        return snapshot[0][0].value
    except Exception as e:
        logger.error(f"Error getting attendance count: {e}")
        # Fallback to manual stream if count() fails (unlikely)
        count = 0
        async for _ in attendance_query.stream():
            count += 1
        return count


