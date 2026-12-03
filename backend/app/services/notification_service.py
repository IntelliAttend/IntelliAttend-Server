"""
Notification Service — FCM silent pings and cache invalidation.
"""

import asyncio
import json
import logging
from functools import partial

from firebase_admin import messaging
from firebase_admin.exceptions import FirebaseError

from app.core import redis as redis_core
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.device_token import DeviceToken
from app.services.common.hydration_base import invalidate_hydration_cache

logger = logging.getLogger(__name__)

INVALIDATION_CHANNEL = "cache:invalidate"


class NotificationService:
    @staticmethod
    async def send_silent_sync_ping(
        user_id: str,
        action: str = "INVALIDATE_LOCAL_DB",
        target: str = "timetable",
    ) -> None:
        """Send a silent FCM data message + Redis pub/sub invalidation."""
        await asyncio.gather(
            NotificationService._publish_redis_invalidation(user_id, action, target),
            NotificationService._send_fcm_ping(user_id, action, target),
            return_exceptions=True,
        )

    @staticmethod
    async def _send_fcm_ping(user_id: str, action: str, target: str) -> None:
        """Query device FCM token and send silent data message."""
        try:
            factory = get_session_factory()
            async with factory() as session:
                from sqlalchemy import select

                stmt = scope_select(select(DeviceToken), DeviceToken).where(
                    DeviceToken.user_id == user_id,
                    DeviceToken.active == True,
                )
                result = await session.execute(stmt)
                devices = list(result.scalars().all())

            if not devices:
                logger.debug("No FCM-registered device for user=%s", user_id)
                return

            loop = asyncio.get_running_loop()
            stale_tokens: list[str] = []
            for device in devices:
                message = messaging.Message(
                    data={
                        "action": action,
                        "target": target,
                        "user_id": user_id,
                        "type": "SILENT_SYNC_PING",
                    },
                    token=device.token,
                )
                try:
                    await loop.run_in_executor(None, partial(messaging.send, message))
                except FirebaseError as e:
                    if e.code in ("UNREGISTERED", "INVALID_ARGUMENT"):
                        stale_tokens.append(device.token)
                    else:
                        logger.warning("FCM send failed for user=%s: %s", user_id, e)

            if stale_tokens:
                async with factory() as session:
                    from sqlalchemy import update

                    update_stmt = (
                        update(DeviceToken)
                        .where(DeviceToken.token.in_(stale_tokens))
                        .values(active=False)
                    )
                    await session.execute(update_stmt)
                    await session.commit()
                logger.info(
                    "Deactivated %d stale FCM token(s) for user=%s", len(stale_tokens), user_id
                )

            logger.info(
                "FCM silent ping sent to %d device(s) for user=%s (stale=%d)",
                len(devices),
                user_id,
                len(stale_tokens),
            )

        except Exception as e:
            logger.warning("FCM silent ping failed for user=%s: %s", user_id, e)

    @staticmethod
    async def _publish_redis_invalidation(user_id: str, action: str, target: str) -> None:
        """Publish cache invalidation event to Redis pub/sub."""
        if not redis_core.redis_client:
            return
        try:
            payload = json.dumps(
                {
                    "user_id": user_id,
                    "action": action,
                    "target": target,
                    "type": "INVALIDATE_HYDRATION_CACHE",
                }
            )
            await redis_core.redis_client.publish(INVALIDATION_CHANNEL, payload)
            await invalidate_hydration_cache(
                "faculty"
                if "@" in user_id and user_id.split("@")[0].startswith("fac")
                else "student",
                user_id,
            )
        except Exception as e:
            logger.warning("Redis invalidation publish failed: %s", e)

    @staticmethod
    async def broadcast_invalidation(
        user_ids: list[str],
        action: str = "INVALIDATE_LOCAL_DB",
        target: str = "timetable",
    ) -> None:
        """Send silent sync pings to multiple users concurrently."""
        tasks = [NotificationService.send_silent_sync_ping(uid, action, target) for uid in user_ids]
        await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    async def send_substitution_notification(
        faculty_id: str, slot_id: str, date_str: str, code: str
    ) -> None:
        """Notify a faculty member about a substitution."""
        await NotificationService.send_silent_sync_ping(
            user_id=faculty_id,
            action="SUBSTITUTION",
            target="timetable",
        )
