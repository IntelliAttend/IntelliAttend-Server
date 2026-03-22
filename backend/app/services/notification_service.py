import logging
from firebase_admin import messaging
from typing import Dict, Any

logger = logging.getLogger(__name__)

class NotificationService:
    @staticmethod
    async def send_gate_pass_notification(student_id: str, token: str, expires_in_minutes: int):
        """
        Send a silent push notification to the student with the gate pass token.
        
        Args:
            student_id: The ID of the student to receive the notification.
            token: The cryptographic JWT token.
            expires_in_minutes: Expiry time in minutes for display.
        """
        try:
            # In a real scenario, we would fetch the student's FCM token from the database
            # For this MVP, we assume the student is subscribed to a topic or we have their token
            # For now, let's use a topic based on student_id
            topic = f"student_{student_id}"
            
            message = messaging.Message(
                notification=messaging.Notification(
                    title="Gate Pass Issued",
                    body=f"Valid for {expires_in_minutes} minutes. Present the QR code at the gate.",
                ),
                data={
                    "type": "GATE_PASS",
                    "token": token,
                    "expires_in": str(expires_in_minutes),
                },
                topic=topic,
            )
            
            response = messaging.send(message)
            logger.info(f"Successfully sent FCM message: {response}")
            return True
        except Exception as e:
            logger.error(f"Error sending FCM notification: {str(e)}")
            return False

    @staticmethod
    async def send_to_token(fcm_token: str, title: str, body: str, data: Dict[str, str] = None):
        """Send notification to a specific device token"""
        try:
            message = messaging.Message(
                notification=messaging.Notification(
                    title=title,
                    body=body,
                ),
                data=data or {},
                token=fcm_token,
            )
            response = messaging.send(message)
            logger.info(f"Successfully sent FCM message to token: {response}")
            return True
        except Exception as e:
            logger.error(f"Error sending FCM notification to token: {str(e)}")
            return False
