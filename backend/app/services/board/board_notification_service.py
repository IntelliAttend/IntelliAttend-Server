"""
BoardNotificationService - Writes notifications to Firestore for SmartBoard display
"""

import logging
from datetime import UTC, datetime
from typing import Optional

from google.cloud.firestore import SERVER_TIMESTAMP

from app.core.firebase import db
from app.schemas.board_notification_schema import BoardNotificationCreate
from app.utils.sanitize import sanitize_text

logger = logging.getLogger(__name__)


class BoardNotificationService:
    COLLECTION_NAME = "notifications"

    @staticmethod
    async def send_notification(data: BoardNotificationCreate) -> str:
        doc = {
            "smart_board_id": data.smart_board_id,
            "title": sanitize_text(data.title or "Notification"),
            "body": sanitize_text(data.body or ""),
            "type": data.type or "info",
            "created_at": SERVER_TIMESTAMP,
            "read": False,
        }
        doc_ref = await db.collection(BoardNotificationService.COLLECTION_NAME).add(doc)
        logger.info(
            "Notification sent to board %s (id=%s, type=%s)",
            data.smart_board_id, doc_ref.id, doc["type"],
        )
        return doc_ref.id

    @staticmethod
    async def send_bulk_notifications(notifications: list[BoardNotificationCreate]) -> list[str]:
        ids: list[str] = []
        for notif in notifications:
            doc_id = await BoardNotificationService.send_notification(notif)
            ids.append(doc_id)
        return ids

    @staticmethod
    async def send_attendance_alert(
        smart_board_id: str,
        title: str,
        body: str,
    ) -> str:
        return await BoardNotificationService.send_notification(
            BoardNotificationCreate(
                smart_board_id=smart_board_id,
                title=title,
                body=body,
                type="attendance",
            )
        )

    @staticmethod
    async def send_system_alert(
        smart_board_id: str,
        title: str,
        body: str,
    ) -> str:
        return await BoardNotificationService.send_notification(
            BoardNotificationCreate(
                smart_board_id=smart_board_id,
                title=title,
                body=body,
                type="system",
            )
        )

    @staticmethod
    async def send_warning(
        smart_board_id: str,
        title: str,
        body: str,
    ) -> str:
        return await BoardNotificationService.send_notification(
            BoardNotificationCreate(
                smart_board_id=smart_board_id,
                title=title,
                body=body,
                type="warning",
            )
        )

    @staticmethod
    async def send_message(
        smart_board_id: str,
        title: str,
        body: str,
    ) -> str:
        return await BoardNotificationService.send_notification(
            BoardNotificationCreate(
                smart_board_id=smart_board_id,
                title=title,
                body=body,
                type="message",
            )
        )
