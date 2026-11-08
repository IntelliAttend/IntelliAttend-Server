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

FALLBACK_PRIORITY_MAP: dict[str, str] = {
    "emergency": "P0",
    "alert": "P1",
    "warning": "P2",
    "system": "P2",
    "attendance": "P3",
    "message": "P3",
    "info": "P3",
}

FALLBACK_DISPLAY_MODE_MAP: dict[str, str] = {
    "emergency": "full_screen",
    "alert": "overlay",
    "warning": "reminder",
    "system": "reminder",
    "attendance": "default",
    "message": "default",
    "info": "default",
}

P0_EMERGENCY_FIELDS = frozenset({"location", "safe_exit", "assembly_point", "precautionary_steps"})


class BoardNotificationService:
    @staticmethod
    def _resolve_priority_display_mode(data: BoardNotificationCreate) -> tuple[str, str]:
        priority = data.priority
        display_mode = data.display_mode
        notif_type = data.type or "info"

        if not priority or priority not in ("P0", "P1", "P2", "P3"):
            priority = FALLBACK_PRIORITY_MAP.get(notif_type, "P3")

        if not display_mode or display_mode not in (
            "full_screen",
            "overlay",
            "reminder",
            "default",
        ):
            display_mode = FALLBACK_DISPLAY_MODE_MAP.get(notif_type, "default")

        return priority, display_mode

    @staticmethod
    async def send_notification(data: BoardNotificationCreate) -> dict:
        """Send a notification to a SmartBoard.

        Returns dict with:
          - notification_id: str
          - ws_delivered: bool (whether the board had an active WS connection)
        """
        factory = get_session_factory()
        notif_id = str(uuid4())
        notif_type = data.type or "info"
        priority, display_mode = BoardNotificationService._resolve_priority_display_mode(data)

        async with factory() as session:
            payload_data: dict[str, Any] = {
                "smart_board_id": data.smart_board_id,
                "display_mode": display_mode,
            }
            if data.duration_seconds is not None:
                payload_data["duration_seconds"] = data.duration_seconds
            if data.requires_acknowledgement:
                payload_data["requires_acknowledgement"] = True

            if priority == "P0":
                for field in P0_EMERGENCY_FIELDS:
                    value = getattr(data, field, None)
                    if value is not None:
                        payload_data[field] = value

            from app.core.tenancy.repository import stamp_if_context

            notif = StoredNotification(
                id=notif_id,
                user_id=data.smart_board_id,
                type=notif_type,
                priority=priority,
                title=data.title,
                body=data.body,
                data=payload_data,
            )
            stamp_if_context(notif)
            session.add(notif)
            await session.commit()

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
            requires_acknowledgement=data.requires_acknowledgement,
            data=payload_data,
        )

        ws_result = await manager.broadcast_to_board(data.smart_board_id, ws_payload)
        local_subscribers = ws_result.get("subscriber_count", 0) > 0

        # Also check Redis presence — the board may be connected on another
        # Cloud Run instance (delivered via Redis backplane).
        ws_delivered = local_subscribers
        if not ws_delivered:
            try:
                from app.core.redis import redis_client

                if redis_client:
                    presence = await redis_client.get(f"presence:board:{data.smart_board_id}")
                    ws_delivered = presence is not None
            except Exception as e:
                logger.warning(
                    "Failed to check Redis presence for board=%s: %s", data.smart_board_id, e
                )

        logger.info(
            "Board notification %s stored for board=%s (priority=%s display_mode=%s ws_delivered=%s local=%s)",
            notif_id[:8],
            data.smart_board_id,
            priority,
            display_mode,
            ws_delivered,
            local_subscribers,
        )

        return {
            "notification_id": notif_id,
            "ws_delivered": ws_delivered,
        }

    @staticmethod
    async def send_bulk_notifications(notifications: list[BoardNotificationCreate]) -> list[dict]:
        results: list[dict] = []
        for notif in notifications:
            result = await BoardNotificationService.send_notification(notif)
            results.append(result)
        return results

    @staticmethod
    async def send_attendance_alert(
        smart_board_id: str,
        title: str,
        body: str,
    ) -> dict:
        return await BoardNotificationService.send_notification(
            BoardNotificationCreate(
                smart_board_id=smart_board_id,
                title=title,
                body=body,
                type="attendance",
                priority="P3",
                display_mode="default",
            )
        )

    @staticmethod
    async def send_system_alert(
        smart_board_id: str,
        title: str,
        body: str,
    ) -> dict:
        return await BoardNotificationService.send_notification(
            BoardNotificationCreate(
                smart_board_id=smart_board_id,
                title=title,
                body=body,
                type="system",
                priority="P2",
                display_mode="reminder",
            )
        )

    @staticmethod
    async def send_warning(
        smart_board_id: str,
        title: str,
        body: str,
    ) -> dict:
        return await BoardNotificationService.send_notification(
            BoardNotificationCreate(
                smart_board_id=smart_board_id,
                title=title,
                body=body,
                type="warning",
                priority="P2",
                display_mode="reminder",
            )
        )

    @staticmethod
    async def send_message(
        smart_board_id: str,
        title: str,
        body: str,
    ) -> dict:
        return await BoardNotificationService.send_notification(
            BoardNotificationCreate(
                smart_board_id=smart_board_id,
                title=title,
                body=body,
                type="message",
                priority="P3",
                display_mode="default",
            )
        )
