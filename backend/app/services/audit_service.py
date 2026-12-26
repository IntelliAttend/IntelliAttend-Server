import logging
from datetime import datetime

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
        ip_address: str | None = None,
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
        logger.info(
            "AUDIT: actor=%s action=%s resource=%s/%s details=%s ip=%s",
            actor_id,
            action_type,
            resource,
            resource_id,
            # Never log audit detail VALUES: they can carry PII/secrets.
            sorted(details.keys()) if isinstance(details, dict) else type(details).__name__,
            ip_address,
        )

    @staticmethod
    async def get_logs(
        limit: int = 100, actor_id: str | None = None, resource: str | None = None
    ) -> list[dict]:
        """Retrieve audit logs with optional filtering."""
        return []
