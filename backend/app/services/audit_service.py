import logging
from datetime import datetime

from google.cloud import firestore
from google.cloud.firestore import FieldFilter

from app.core.firebase import db

logger = logging.getLogger(__name__)


class AuditService:
    """
    Service for immutable audit logging of all administrative actions.
    Logs are append-only and contain actor details, action type, changes, and timestamps.
    """

    COLLECTION_LOGS = "audit_logs"

    @staticmethod
    async def log_action(
        actor_id: str,
        action_type: str,
        resource: str,
        resource_id: str,
        details: dict,
        ip_address: str = None,
    ):
        """
        Log an administrative action.

        Args:
            actor_id (str): UID of the user performing the action.
            action_type (str): Type of action (e.g., CREATE, UPDATE, DELETE, LOGIN).
            resource (str): The resource being acted upon (e.g., TENANT, CONFIG, USER).
            resource_id (str): ID of the specific resource.
            details (dict): Structured details of the change (e.g., diffs).
            ip_address (str): IP address of the actor.
        """
        try:
            from datetime import timedelta, timezone

            from app.core.firebase import SERVER_TIMESTAMP

            # Calculate IST (UTC + 5:30)
            ist_tz = timezone(timedelta(hours=5, minutes=30))
            now_ist = datetime.now(ist_tz)

            log_entry = {
                "actor_id": actor_id,
                "action_type": action_type.upper(),
                "resource": resource.upper(),
                "resource_id": resource_id,
                "details": details,
                "ip_address": ip_address,
                "timestamp": SERVER_TIMESTAMP,
                "timestamp_ist": now_ist.strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),  # Indian Standard Time string
                "created_at_iso": datetime.utcnow().isoformat(),
            }

            # Add to Firestore
            # We use add() to generate a unique ID
            _, doc_ref = await db.collection(AuditService.COLLECTION_LOGS).add(log_entry)
            logger.info(
                f"Audit Log created: {doc_ref.id} | {action_type} on {resource}/{resource_id} by {actor_id}"
            )

            return doc_ref.id

        except Exception as e:
            # Audit logging failure is critical, we log to stderr at minimum
            logger.critical(f"FAILED TO WRITE AUDIT LOG: {e}")
            # In a strict environment, we might re-raise to block the action,
            # effectively "failing closed" if auditing fails.
            pass

    @staticmethod
    async def get_logs(limit: int = 100, actor_id: str = None, resource: str = None) -> list[dict]:
        """
        Retrieve audit logs with optional filtering.
        """
        query = db.collection(AuditService.COLLECTION_LOGS).order_by(
            "timestamp", direction=firestore.Query.DESCENDING
        )

        if actor_id:
            query = query.where(filter=FieldFilter("actor_id", "==", actor_id))
        if resource:
            query = query.where(filter=FieldFilter("resource", "==", resource))

        results = []
        async for doc in query.limit(limit).stream():
            results.append({"id": doc.id, **doc.to_dict()})
        return results
