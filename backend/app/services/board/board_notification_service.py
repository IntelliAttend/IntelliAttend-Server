"""
BoardNotificationService - Writes notifications to PostgreSQL for SmartBoard display
"""

import logging
from datetime import UTC, datetime
from typing import Optional
from uuid import uuid4

from app.core.database import get_session_factory
from app.models.notification import StoredNotification
from app.schemas.board_notification_schema import BoardNotificationCreate

logger = logging.getLogger(__name__)


class BoardNotificationService:

    @staticmethod
    async def send_notification(data: BoardNotificationCreate) -> str:
        factory = get_session_factory()
        notif_id = str(uuid4())
        async with factory() as session:
            notif = StoredNotification(
                id=notif_id,
                user_id=data.smart_board_id,
                type=data.type or "info",
                title=data.title,
                body=data.body,
                data={
                    "smart_board_id": data.smart_board_id,
                },
            )
            session.add(notif)
            await session.commit()
        logger.info("Board notification %s stored for board=%s", notif_id[:8], data.smart_board_id)
        return notif_id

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
