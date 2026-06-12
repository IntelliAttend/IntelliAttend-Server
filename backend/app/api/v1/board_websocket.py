"""
SmartBoard WebSocket Telemetry (v3.1 Protocol)
URL: ws://<host>/ws/board?session_id={id}&token={jwt}

TWO-FACTOR AUTH:
  Factor 1 — JWT bearer token in URL query param (proves board obtained
              access_token from OTP verify).
  Factor 2 — session_secret sent as first message after connect (proves
              board holds the half-secret from OTP verify response).

If either factor is missing or wrong, the server closes with code 1008
and sends NO data — not even full_state_sync.
"""

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.security import decode_token
from app.repositories.attendance_repository import AttendanceRepository
from app.services.auth.token_validator import TokenValidator
from app.services.system.broadcast_helper import build_full_state_sync_payload, resolve_student_email
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/board")
async def board_websocket_endpoint(websocket: WebSocket):
    """
    Dedicated WebSocket for SmartBoard telemetry.

    Two-factor authentication:
      1. JWT token in ?token= query param (bearer proof)
      2. session_secret sent as {"type": "verify", "secret": "..."}
         immediately after connect (knowledge proof)

    After both factors pass, the server sends full_state_sync and enters
    the event loop (ATTENDANCE_MARKED broadcasts, ping/pong keep-alive).
    """
    session_id = websocket.query_params.get("session_id")
    token = websocket.query_params.get("token")

    # ── Factor 1: JWT bearer token ──────────────────────────────────────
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

    # ── Factor 2: session_secret knowledge proof ────────────────────────
    # The board MUST present the session_secret (returned in OTP verify
    # response) within 10 seconds. This prevents URL-leakage attacks:
    # even if someone intercepts the JWT in the URL, they cannot proceed
    # without the half-secret.
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
        handshake = json.loads(raw)
        if handshake.get("type") != "verify" or not handshake.get("secret"):
            await websocket.close(code=1008, reason="Missing verify handshake")
            return

        stored = await TokenValidator.get_session_secret_from_cache(session_id)
        if not stored:
            await websocket.close(code=1008, reason="Session not found")
            return

        if handshake["secret"] != stored.get("secret"):
            logger.warning("session_secret mismatch for session %s — closing", session_id)
            await websocket.close(code=1008, reason="Invalid secret")
            return
    except asyncio.TimeoutError:
        await websocket.close(code=1008, reason="Verify handshake timeout")
        return
    except (json.JSONDecodeError, Exception) as e:
        await websocket.close(code=1008, reason=f"Handshake error: {str(e)}")
        return

    # 3. Connect via global manager (room format: "session_{session_id}")
    #    Both factors verified — board is authenticated.
    await manager.connect(websocket, f"session_{session_id}")
    logger.info("SmartBoard authenticated for session %s (JWT + secret)", session_id)

    # 4. Send full_state_sync — the board seat grid needs to know
    #    which students have already been marked present.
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

        sync_payload = build_full_state_sync_payload(
            session_id=session_id,
            total_present=len(present_students),
            total_students=len(present_students),
            present_students=present_students,
        )
        await websocket.send_json(sync_payload)
        logger.info("full_state_sync sent to board for session %s (%d present)", session_id, len(present_students))
    except Exception as e:
        logger.warning("Failed to send full_state_sync for session %s: %s", session_id, e)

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
