import logging
from datetime import UTC, datetime
from typing import Any, Optional
from uuid import uuid4

from app.core.database import get_session_factory
from app.models.notification import StoredNotification
from app.schemas.board_notification_schema import BoardNotificationCreate
from app.services.system.broadcast_helper import build_notification_payload
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)

PRIORITY_MAP: dict[str, str] = {
    "emergency": "P1",
    "alert": "P1",
    "warning": "P2",
    "system": "P2",
    "attendance": "P3",
    "message": "P3",
    "info": "P3",
}

DISPLAY_MODE_MAP: dict[str, str] = {
    "emergency": "full_screen",
    "alert": "overlay",
    "warning": "reminder",
    "system": "reminder",
    "attendance": "default",
    "message": "default",
    "info": "default",
}


class BoardNotificationService:

    @staticmethod
    async def send_notification(data: BoardNotificationCreate) -> str:
        factory = get_session_factory()
        notif_id = str(uuid4())
        notif_type = data.type or "info"
        priority = PRIORITY_MAP.get(notif_type, "P3")
        display_mode = DISPLAY_MODE_MAP.get(notif_type, "default")

        async with factory() as session:
            notif = StoredNotification(
                id=notif_id,
                user_id=data.smart_board_id,
                type=notif_type,
                priority=priority,
                title=data.title,
                body=data.body,
                data={
                    "smart_board_id": data.smart_board_id,
                    "display_mode": display_mode,
                    "duration_seconds": data.duration_seconds,
                },
            )
            session.add(notif)
            await session.commit()

        payload_data: dict[str, Any] = {
            "smart_board_id": data.smart_board_id,
            "source": "board_service",
            "display_mode": display_mode,
        }
        if data.duration_seconds is not None:
            payload_data["duration_seconds"] = data.duration_seconds

        ws_payload = build_notification_payload(
            event_id=str(uuid4()),
            notification_id=notif_id,
            institution_id="",
            version=1,
            priority=priority,
            notification_type=notif_type,
            display_mode=display_mode,
            title=data.title,
            body=data.body,
            data=payload_data,
        )
        try:
            await manager.broadcast_to_board(data.smart_board_id, ws_payload)
            logger.debug("Board notification %s broadcast to board=%s (display_mode=%s)", notif_id[:8], data.smart_board_id, display_mode)
        except Exception as e:
            logger.warning("Board notification WS broadcast failed: %s", e)

        logger.info("Board notification %s stored + WS broadcast for board=%s (display_mode=%s)", notif_id[:8], data.smart_board_id, display_mode)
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
