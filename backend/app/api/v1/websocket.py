"""
Legacy WebSocket routes removed. All WebSocket functionality is consolidated
in unified_ws.py (/ws). This module exists only for the notify_attendance_marked
utility that reactive_attendance_service.py still imports.
"""

import logging

from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)


async def notify_attendance_marked(session_id: str, student_name: str = "") -> None:
    """Broadcast an attendance_marked event to the attendance room (legacy compat)."""
    try:
        await manager.broadcast_to_attendance(
            session_id,
            {
                "event": "attendance_marked",
                "session_id": session_id,
                "student_name": student_name,
            },
        )
    except Exception as e:
        logger.warning("notify_attendance_marked failed for %s: %s", session_id, e)
