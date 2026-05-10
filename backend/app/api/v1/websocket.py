"""
WebSocket routes for real-time updates - Firestore version
"""

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from google.cloud.firestore import FieldFilter

from app.core.firebase import db
from app.core.security import decode_token
from app.services.websocket_manager import manager

logger = logging.getLogger(__name__)

router = APIRouter()


@router.websocket("/admin/heatmap")
async def websocket_admin_heatmap(websocket: WebSocket):
    """
    PRD 2.0: Dean/Admin Dashboard Telemetry.
    Broadcasts aggregated campus metrics every 3 seconds.
    """
    token = websocket.query_params.get("token")
    if not token:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing authentication token")
        return

    try:
        payload = decode_token(token)
        role = payload.get("role")
        if role not in ["admin", "super_admin"]:
            await websocket.accept()
            await websocket.close(code=1008, reason="Unauthorized: Insufficient privileges")
            return
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Token verification failed: {str(e)}")
        return

    # Subscribe to the global admin channel
    await manager.connect(websocket, global_channel="admin_heatmap")

    try:
        while True:
            # Keep alive and handle pings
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
    PRD 1.0: Faculty App Live Updates.
    Subscribe to a specific session room for student scan events.
    """
    # 1. Verify token
    token = websocket.query_params.get("token")
    if not token:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing authentication token")
        return

    try:
        payload = decode_token(token)
        # For Faculty, ensure they belong to this session or are admin
        if payload.get("sub") != session_id and payload.get("role") != "admin":
            # For SmartBoard, sub is session_id. For Faculty, we might need a different check
            pass
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Token verification failed: {str(e)}")
        return

    # 2. Connect client to specific room
    await manager.connect(websocket, room_id=f"session_{session_id}")

    # 3. Full State Sync (Reconnection Recovery)
    attendance_count = await get_attendance_count(session_id)

    await manager.broadcast_to_room(
        f"session_{session_id}",
        {
            "type": "full_state_sync",
            "session_id": session_id,
            "total_present": attendance_count,
            "message": "Connected and state synchronized",
        },
    )

    try:
        while True:
            # Heartbeat and keep-alive
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)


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


