"""
Board Notification API - Push notifications to SmartBoard displays
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.core.security import get_current_user
from app.schemas.board_notification_schema import (
    BoardNotificationBatchCreate,
    BoardNotificationCreate,
)
from app.services.board.board_notification_service import BoardNotificationService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/notifications", response_model=dict)
async def send_notification(
    data: BoardNotificationCreate,
    current_user: Any = Depends(get_current_user),
):
    """Send a notification to a specific SmartBoard."""
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    try:
        result = await BoardNotificationService.send_notification(data)
        return {
            "success": True,
            "notification_id": result["notification_id"],
            "ws_delivered": result["ws_delivered"],
        }
    except Exception as e:
        logger.error("send_notification failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to send notification.")


@router.post("/notifications/batch", response_model=dict)
async def send_batch_notifications(
    data: BoardNotificationBatchCreate,
    current_user: Any = Depends(get_current_user),
):
    """Send notifications to multiple boards (or multiple to one board) in a single call."""
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    try:
        results = await BoardNotificationService.send_bulk_notifications(data.notifications)
        return {
            "success": True,
            "batch_size": len(results),
            "ws_delivered_count": sum(1 for r in results if r.get("ws_delivered")),
            "results": results,
        }
    except Exception as e:
        logger.error("send_batch_notifications failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to send batch notifications.")
