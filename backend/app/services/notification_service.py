"""
Notification Service - Handles FCM silent pings and sync invalidation
"""

import logging
from firebase_admin import messaging
from app.core.config import settings

logger = logging.getLogger(__name__)

class NotificationService:
    @staticmethod
    async def send_silent_sync_ping(faculty_id: str, action: str = "INVALIDATE_LOCAL_DB", target: str = "timetable"):
        """
        Send a silent FCM data message to a faculty member's device(s).
        This triggers an immediate background /sync call in the mobile app.
        """
        from app.core.firebase import db
        
        # 1. Fetch faculty's device tokens from Firestore
        # Assuming devices are stored in a subcollection under 'faculty' or a 'tokens' property
        faculty_doc = await db.collection("faculty").document(faculty_id).get()
        if not faculty_doc.exists:
            logger.warning("FCM: Faculty %s not found for silent ping", faculty_id)
            return False
            
        # For simplicity, we assume 'fcm_tokens' is a list of Strings on the faculty record
        tokens = faculty_doc.to_dict().get("fcm_tokens", [])
        if not tokens:
            logger.info("FCM: No device tokens found for faculty %s", faculty_id)
            return False

        # 2. Build the message
        data_payload = {
            "action": action,
            "target": target,
            "message": "Dynamic schedule update received."
        }

        # 3. Send message to all registered devices
        success_count = 0
        for token in tokens:
            try:
                message = messaging.Message(
                    data=data_payload,
                    token=token
                )
                messaging.send(message)
                success_count += 1
            except Exception as e:
                logger.error("FCM: Failed to send ping to token %s...: %s", token[:10], e)

        logger.info("FCM: Sent silent sync ping to %d device(s) for faculty %s", success_count, faculty_id)
        return success_count > 0
