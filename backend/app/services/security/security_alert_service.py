import logging
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, Optional

from app.core.config import settings
from app.core.firebase import SERVER_TIMESTAMP, db
from app.schemas.security_schema import SecurityEventCreate
from google.cloud.firestore_v1.base_query import FieldFilter

logger = logging.getLogger(__name__)


class SecurityAlertService:
    """
    Service for multi-channel institutional security notifications.
    Handles persistence (Audit Logs) and broadcasting (Email/FCM).
    """

    COLLECTION_NAME = "SecurityEvents"

    @staticmethod
    async def log_and_notify(event: SecurityEventCreate) -> str:
        """
        1. Persists the security event to Firestore.
        2. Routes to appropriate notification channels based on severity.
        """
        # 1. Persistence (Audit Trail)
        event_data = event.model_dump()
        event_data["timestamp"] = SERVER_TIMESTAMP
        event_data["is_resolved"] = False

        doc_ref = db.collection(SecurityAlertService.COLLECTION_NAME).document()
        await doc_ref.set(event_data)
        event_id = doc_ref.id

        logger.warning("🚨 Security Event Logged: %s - %s", event.event_type, event.description)

        # 2. Institutional Routing (Email)
        if event.severity in ["HIGH", "CRITICAL"]:
            # We don't block the main thread for email sending
            import asyncio

            asyncio.create_task(SecurityAlertService._send_institutional_email(event))

        # 3. Mobile Admin Routing (FCM)
        try:
            from firebase_admin import messaging
            
            message = messaging.Message(
                notification=messaging.Notification(
                    title=f"🚨 Security Alert: {event.event_type}",
                    body=event.description,
                ),
                topic="admin_alerts",
                data={
                    "event_type": event.event_type,
                    "severity": event.severity,
                    "event_id": event_id,
                },
            )
            messaging.send(message)
            logger.info("📱 FCM Security Alert broadcasted to 'admin_alerts' topic")
        except Exception as fcm_error:
            logger.warning("⚠️ FCM alert failed (likely not initialized or no admin apps): %s", fcm_error)

        return event_id

    @staticmethod
    async def _send_institutional_email(event: SecurityEventCreate):
        """
        Sends a professional security alert to the registered institutional admin.
        """
        if not all([settings.SMTP_USER, settings.SMTP_PASSWORD]):
            logger.info(
                "ℹ️ SMTP credentials not configured. Skipping email alert for %s", event.event_type
            )
            return

        try:
            msg = MIMEMultipart()
            msg["From"] = settings.SMTP_USER
            msg["To"] = settings.ADMIN_NOTIFICATION_EMAIL
            msg["Subject"] = f"⚠️ SECURITY ALERT: {event.event_type} at IntelliAttend"

            body = f"""
            <h3>IntelliAttend Institutional Security Alert</h3>
            <p>A high-severity security event has been detected in your environment.</p>
            <hr/>
            <table border="0">
                <tr><td><b>Event Type:</b></td><td>{event.event_type}</td></tr>
                <tr><td><b>Severity:</b></td><td><span style="color:red">{event.severity}</span></td></tr>
                <tr><td><b>User/ID:</b></td><td>{event.user_id or "Anonymous"} ({event.role or "Unknown"})</td></tr>
                <tr><td><b>Description:</b></td><td>{event.description}</td></tr>
                <tr><td><b>Time:</b></td><td>{datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC")}</td></tr>
            </table>
            <hr/>
            <p><i>Metadata: {event.metadata}</i></p>
            <p>Please log in to the <b>IntelliAttend Admin Dashboard</b> to take action or perform a <b>Force Clear</b> on the affected account.</p>
            """
            msg.attach(MIMEText(body, "html"))

            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
                server.starttls()
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.send_message(msg)

            logger.info("📧 Security Alert Email sent to %s", settings.ADMIN_NOTIFICATION_EMAIL)
        except Exception as e:
            logger.error("❌ Failed to send security email: %s", e)

    @staticmethod
    async def list_events(limit: int = 50, unresolved_only: bool = False) -> list[dict]:
        """
        Fetches security events for the Admin Dashboard.
        """
        query = db.collection(SecurityAlertService.COLLECTION_NAME).order_by(
            "timestamp", direction="DESCENDING"
        )

        if unresolved_only:
            query = query.where(filter=FieldFilter("is_resolved", "==", False))

        docs = await query.limit(limit).get()
        return [{"id": d.id, **d.to_dict()} for d in docs]
