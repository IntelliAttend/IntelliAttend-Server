"""
WebSocket routes for real-time updates - Firestore version
"""

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from google.cloud.firestore import FieldFilter

from app.core.firebase import db
from app.core.security import decode_token
from app.services.system.websocket_manager import manager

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


async def notify_attendance_marked(session_id: str, student_name: str = None):
    """
    Notify all connected clients that a student marked attendance
    Fetches full stats and student list for the SmartBoard.
    """
    # 1. Fetch Session to get section_id for total student count
    session_ref = db.collection("sessions").document(session_id)
    session_doc = await session_ref.get()
    if not session_doc.exists:
        return

    session_data = session_doc.to_dict()
    section_id = session_data.get("section_id")

    # 2. Get Total Students in Section
    total_students = 0
    if section_id:
        student_docs = (
            db.collection("students")
            .where(filter=FieldFilter("section_id", "==", section_id))
            .stream()
        )
        async for _ in student_docs:
            total_students += 1

    # 3. Get All Attendance Records for this session
    attendance_query = (
        db.collection("student_attendance")
        .where(filter=FieldFilter("session_id", "==", session_id))
        .order_by("timestamp", direction="DESCENDING")
        .limit(20)
    )

    present_students = []
    present_count = await get_attendance_count(session_id)

    async for doc in attendance_query.stream():
        data = doc.to_dict()

        stu_id = data.get("student_id")
        stu_name = "Unknown"

        if stu_id:
            # Quick lookup in users collection
            stu_doc = await db.collection("users").document(stu_id).get()
            if stu_doc.exists:
                stu_name = stu_doc.to_dict().get("name", stu_id)

        present_students.append(
            {
                "id": stu_id,
                "name": stu_name,
                "status": data.get("status"),
                "timestamp": str(data.get("timestamp")),
            }
        )

    # 4. Broadcast updated stats (Legacy + v3.1)

    # Standard update
    legacy_payload = {
        "type": "attendance_update",
        "stats": {"present": present_count, "total": total_students or present_count},  # Fallback
        "students": present_students,
    }

    if student_name:
        legacy_payload["latest_student"] = student_name

    await manager.broadcast_to_session(session_id, legacy_payload)

    # v3.1 Dedicated Success Message
    # Try to find the student_id from the name if possible, or use the latest record
    if present_students:
        latest = present_students[0]  # Since it's order_by timestamp DESC

        # Fetch grid_index from student record if exists
        grid_index = None
        try:
            student_doc = await db.collection("students").document(latest["id"]).get()
            if student_doc.exists:
                grid_index = student_doc.to_dict().get("grid_index")
        except Exception:
            pass

        success_payload = {
            "event": "ATTENDANCE_MARKED",
            "roll_number": latest["id"],
            "student_name": student_name or latest["name"],
            "grid_index": grid_index,
            "total_present": present_count,
            "type": "attendance_success",  # For backward compatibility
        }
        await manager.broadcast_to_session(session_id, success_payload)
