"""
Notification Service - Handles FCM silent pings and sync invalidation
"""

import logging

from firebase_admin import messaging

logger = logging.getLogger(__name__)


class NotificationService:
    @staticmethod
    async def send_silent_sync_ping(
        user_id: str, action: str = "INVALIDATE_LOCAL_DB", target: str = "timetable"
    ):
        """
        Send a silent FCM data message to a user's device(s).
        """
        from app.core.firebase import db

        # 1. Fetch user's device tokens from unified 'users' collection
        user_doc = await db.collection("users").document(user_id).get()
        if not user_doc.exists:
            logger.warning("FCM: User %s not found for silent ping", user_id)
            return False

        data = user_doc.to_dict()
        tokens = data.get("fcm_tokens", [])
        if not tokens:
            logger.info("FCM: No device tokens found for user %s", user_id)
            return False

        # 2. Build the message
        data_payload = {
            "action": action,
            "target": target,
            "message": "Dynamic schedule update received.",
        }

        # 3. Send message to all registered devices using Multicast (P2)
        if tokens:
            try:
                messages = [messaging.Message(data=data_payload, token=token) for token in tokens]
                response = messaging.send_each(messages)
                success_count = response.success_count
                logger.info(
                    "FCM: Sent silent sync ping to %d/%d device(s) for user %s",
                    success_count, len(tokens), user_id
                )
            except Exception as e:
                logger.error("FCM Multicast failed for user %s: %s", user_id, e)
                success_count = 0
        else:
            success_count = 0

        return success_count > 0

    @staticmethod
    async def send_substitution_notification(
        faculty_id: str, slot_id: str, date_str: str, code: str
    ):
        """
        Broadcasts the alphanumeric substitution code to the faculty's mobile app.
        """
        from app.core.firebase import db

        user_doc = await db.collection("users").document(faculty_id).get()
        if not user_doc.exists:
            return False

        tokens = user_doc.to_dict().get("fcm_tokens", [])
        if not tokens:
            return False

        data_payload = {
            "action": "SUBSTITUTION_ASSIGNED",
            "slot_id": slot_id,
            "date": date_str,
            "handshake_code": code,
            "priority": "HIGH",
        }

        # Send to all devices using multicast (P2 — replaces per-token loop to reduce latency)
        try:
            messages = [
                messaging.Message(
                    data=data_payload,
                    notification=messaging.Notification(
                        title="New Substitution Assigned",
                        body=f"You have a substitution class today. Ignition Code: {code}",
                    ),
                    token=token,
                )
                for token in tokens
            ]
            response = messaging.send_each(messages)
            logger.info(
                "FCM: Substitution notification sent to %d/%d device(s) for faculty %s",
                response.success_count, len(tokens), faculty_id,
            )
        except Exception as e:
            logger.error("FCM: Substitution multicast failed for %s: %s", faculty_id, e)

        return True
