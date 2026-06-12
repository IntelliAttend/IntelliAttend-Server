"""
SmartBoard WebSocket Telemetry (legacy — prefer /ws/session/{session_id})
URL: ws://<host>/ws/board?session_id={id}&token={jwt}

Single-factor auth: JWT bearer token in URL query param (proves board
obtained access_token from OTP verify).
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


@router.websocket("/board")
async def board_websocket_endpoint(websocket: WebSocket):
    session_id = websocket.query_params.get("session_id")
    token = websocket.query_params.get("token")

    if not session_id or not token:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing session_id or token")
        return

    try:
        payload = decode_token(token)
        if payload.get("sub") != session_id:
            await websocket.accept()
            await websocket.close(code=1008, reason="Token mismatch")
            return
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
        return

    await websocket.accept()
    await manager.connect(websocket, f"session_{session_id}")
    logger.info("SmartBoard authenticated for session %s", session_id)

    try:
        repo = AttendanceRepository()
        records = await repo.get_session_attendance_list(session_id)
        present_records = [r for r in records if r.get("status") == "present"]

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

        total_students = 0
        try:
            from app.core.redis import redis_client
            if redis_client:
                cached = await redis_client.hget(f"session:{session_id}", "expected_count")
                if cached:
                    total_students = int(cached)
        except Exception:
            pass

        sync_payload = build_full_state_sync_payload(
            session_id=session_id,
            total_present=len(present_students),
            total_students=total_students,
            present_students=present_students,
        )
        await websocket.send_json(sync_payload)
        logger.info("full_state_sync sent to board for session %s (%d present)", session_id, len(present_students))
    except Exception as e:
        logger.warning("Failed to send full_state_sync for session %s: %s", session_id, e)

    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            if message.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        manager.disconnect(websocket)
