"""
WebSocket routes for real-time updates - Firestore version
"""
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.firebase import db
from app.core.security import decode_token
from app.services.websocket_manager import manager

logger = logging.getLogger(__name__)

router = APIRouter()


@router.websocket("/session/{session_id}")
async def websocket_session_endpoint(websocket: WebSocket, session_id: str):
    """
    WebSocket endpoint for real-time session updates

    Clients: SmartBoard portal, Faculty mobile app

    Messages sent to client:
    - qr_update: New QR token (sent by background scheduler)
    - attendance_update: Real-time attendance count and stats
    - session_status: Session state changes

    Usage:
    ws://<host>/api/v1/websocket/session/{session_id}?token={access_token}
    """
    # 1. Verify token
    token = websocket.query_params.get("token")
    if not token:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing authentication token")
        return

    try:
        payload = decode_token(token)
        # For SmartBoard, sub is session_id
        if payload.get("sub") != session_id:
            await websocket.accept()
            await websocket.close(code=1008, reason="Token does not match session")
            return
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Token verification failed: {str(e)}")
        return

    # 2. Verify session exists
    session_ref = db.collection("sessions").document(session_id)
    session_doc = await session_ref.get()

    if not session_doc.exists:
        await websocket.accept()
        await websocket.close(code=1008, reason="Session not found")
        return

    session_data = session_doc.to_dict()
    if session_data.get("status") != "active":
        await websocket.accept()
        await websocket.close(code=1008, reason="Session not active")
        return

    # 3. Connect client
    await manager.connect(websocket, session_id)

    # 4. Send INITIAL STATE (Full Sync)
    # This fulfills the "full_state_sync" requirement for reconnection recovery
    attendance_count = await get_attendance_count(session_id)
    
    # Fetch initial student list
    attendance_query = db.collection("student_attendance").where("session_id", "==", session_id).order_by("timestamp", direction="DESCENDING").limit(50)
    
    initial_students = []
    async for doc in attendance_query.stream():
        data = doc.to_dict()
        stu_id = data.get("student_id")
        
        # Quick lookup in users collection
        stu_doc = await db.collection("users").document(stu_id).get()
        stu_name = stu_doc.to_dict().get("name", stu_id) if stu_doc.exists else stu_id

        initial_students.append({
            "id": stu_id,
            "name": stu_name,
            "status": data.get("status"),
            "timestamp": str(data.get("timestamp"))
        })

    await manager.send_personal_message(
        {
            "type": "full_state_sync",
            "session_id": session_id,
            "total_present": attendance_count,
            "students": initial_students,
            "message": "Connected and state synchronized",
        },
        websocket,
    )

    try:
        # Keep connection alive and listen for messages
        while True:
            data = await websocket.receive_text()

            try:
                message = json.loads(data)

                # Handle ping/pong
                if message.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})

                # Handle refresh request
                elif message.get("type") == "refresh":
                    await notify_attendance_marked(session_id)

            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Invalid JSON"})

    except WebSocketDisconnect:
        manager.disconnect(websocket)

    except Exception as e:
        logger.error(f"WebSocket error: {e}", exc_info=True)
        manager.disconnect(websocket)


async def get_attendance_count(session_id: str) -> int:
    """Get current attendance count for a session using AsyncClient"""
    attendance_query = db.collection("student_attendance").where("session_id", "==", session_id).where("status", "==", "present")
    
    # In older google-cloud-firestore versions, we count manually or use count()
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
        student_docs = db.collection("students").where("section_id", "==", section_id).stream()
        async for _ in student_docs:
            total_students += 1

    # 3. Get All Attendance Records for this session
    attendance_query = db.collection("student_attendance").where("session_id", "==", session_id).order_by("timestamp", direction="DESCENDING").limit(20)
    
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

        present_students.append({
            "id": stu_id,
            "name": stu_name,
            "status": data.get("status"),
            "timestamp": str(data.get("timestamp"))
        })

    # 4. Broadcast updated stats (Legacy + v3.1)
    
    # Standard update
    legacy_payload = {
        "type": "attendance_update",
        "stats": {
            "present": present_count,
            "total": total_students or present_count # Fallback
        },
        "students": present_students
    }
    
    if student_name:
        legacy_payload["latest_student"] = student_name

    await manager.broadcast_to_session(session_id, legacy_payload)

    # v3.1 Dedicated Success Message
    # Try to find the student_id from the name if possible, or use the latest record
    if present_students:
        latest = present_students[0] # Since it's order_by timestamp DESC
        
        # Fetch grid_index from student record if exists
        grid_index = None
        try:
            student_doc = await db.collection("students").document(latest["id"]).get()
            if student_doc.exists:
                grid_index = student_doc.to_dict().get("grid_index")
        except:
            pass

        success_payload = {
            "event": "ATTENDANCE_MARKED",
            "roll_number": latest["id"],
            "student_name": student_name or latest["name"],
            "grid_index": grid_index,
            "total_present": present_count,
            "type": "attendance_success" # For backward compatibility
        }
        await manager.broadcast_to_session(session_id, success_payload)
