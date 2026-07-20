import logging
from typing import Any
from uuid import uuid4

from app.services.system.broadcast_helper import build_notification_payload
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)


def _resolve_room(user_id: str, role: str) -> str:
    if role == "board":
        return f"board:{user_id}"
    if role == "faculty":
        return f"faculty:{user_id}"
    return f"user:{user_id}"


class WebSocketDispatchService:
    @staticmethod
    async def dispatch_to_user(
        user_id: str,
        role: str,
        notification_id: str,
        institution_id: str,
        priority: str = "P3",
        notification_type: str = "broadcast",
        display_mode: str = "default",
        severity: int | None = None,
        title: str | None = None,
        body: str | None = None,
        requires_acknowledgement: bool = False,
        data: dict[str, Any] | None = None,
    ) -> None:
        room = _resolve_room(user_id, role)
        payload = build_notification_payload(
            event_id=str(uuid4()),
            notification_id=notification_id,
            institution_id=institution_id,
            version=1,
            priority=priority,
            notification_type=notification_type,
            display_mode=display_mode,
            severity=severity,
            title=title,
            body=body,
            requires_acknowledgement=requires_acknowledgement,
            data=data,
        )
        try:
            await manager.broadcast_to_room(room, payload)
            logger.debug(
                "WS dispatched to %s for user=%s (display_mode=%s)", room, user_id, display_mode
            )
        except Exception as e:
            logger.warning("WS dispatch failed for %s: %s", room, e)

    @staticmethod
    async def dispatch_to_users(
        user_ids: list[tuple[str, str]],
        notification_id: str,
        institution_id: str,
        priority: str = "P3",
        notification_type: str = "broadcast",
        display_mode: str = "default",
        severity: int | None = None,
        title: str | None = None,
        body: str | None = None,
        requires_acknowledgement: bool = False,
        data: dict[str, Any] | None = None,
    ) -> None:
        import asyncio

        tasks = []
        for uid, role in user_ids:
            tasks.append(
                WebSocketDispatchService.dispatch_to_user(
                    user_id=uid,
                    role=role,
                    notification_id=notification_id,
                    institution_id=institution_id,
                    priority=priority,
                    notification_type=notification_type,
                    display_mode=display_mode,
                    severity=severity,
                    title=title,
                    body=body,
                    requires_acknowledgement=requires_acknowledgement,
                    data=data,
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)
