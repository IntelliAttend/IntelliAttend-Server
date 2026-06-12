"""
SmartBoard WebSocket Telemetry (v3.1 Protocol)
URL: ws://<host>/ws/board?session_id={id}&token={jwt}
"""

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.security import decode_token
from app.services.websocket_manager import manager

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/board")
async def board_websocket_endpoint(websocket: WebSocket):
    """
    Dedicated WebSocket for SmartBoard telemetry.
    Supports real-time 'attendance_success' notifications.
    """
    session_id = websocket.query_params.get("session_id")
    token = websocket.query_params.get("token")

    # 1. Security Check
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

    # 2. Connect via global manager (room format: "session_{session_id}")
    #    All WS broadcasters use f"session_{session_id}" as the room ID.
    await manager.connect(websocket, f"session_{session_id}")
    logger.info(f"SmartBoard linked to session {session_id} via v3.1 WebSocket")

    try:
        while True:
            # Maintain connection and handle pings
            data = await websocket.receive_text()
            message = json.loads(data)
            if message.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        manager.disconnect(websocket)
