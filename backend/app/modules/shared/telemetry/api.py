import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.security import decode_token
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)

router = APIRouter()


@router.websocket("/admin/heatmap")
async def websocket_admin_heatmap(websocket: WebSocket):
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

    await manager.connect(websocket)
    manager.join_global(websocket, "admin_heatmap")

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
    token = websocket.query_params.get("token")
    if not token:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing authentication token")
        return

    try:
        payload = decode_token(token)
        if payload.get("sub") != session_id and payload.get("role") != "admin":
            pass
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Token verification failed: {str(e)}")
        return

    await manager.connect(websocket)
    manager.join_room(websocket, f"attendance:{session_id}")

    await manager.broadcast_to_attendance(
        session_id,
        {
            "type": "full_state_sync",
            "session_id": session_id,
            "total_present": 0,
            "message": "Connected and state synchronized",
        },
    )

    try:
        while True:
            data = await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)
