import logging
from datetime import datetime

from google.cloud.firestore import FieldFilter

from app.core.firebase import db

logger = logging.getLogger(__name__)


class SecurityEventService:
    COLLECTION = "security_logs"

    RATE_LIMIT_EXCEEDED = "RATE_LIMIT_EXCEEDED"
    BRUTE_FORCE_ATTEMPT = "BRUTE_FORCE_ATTEMPT"
    INVALID_JWT = "INVALID_JWT"
    EXPIRED_TOKEN = "EXPIRED_TOKEN"
    TOKEN_REPLAY = "TOKEN_REPLAY"
    DEVICE_REGISTERED = "DEVICE_REGISTERED"
    DEVICE_MISMATCH_DETECTED = "DEVICE_MISMATCH_DETECTED"
    ROOTED_DEVICE_DETECTED = "ROOTED_DEVICE_DETECTED"
    INTEGRITY_CHECK_FAILED = "INTEGRITY_CHECK_FAILED"
    ATTENDANCE_SUBMITTED = "ATTENDANCE_SUBMITTED"
    ATTENDANCE_REJECTED = "ATTENDANCE_REJECTED"
    BLOCKED_ACCOUNT_ACCESS = "BLOCKED_ACCOUNT_ACCESS"
    SUSPICIOUS_REQUEST = "SUSPICIOUS_REQUEST"

    @staticmethod
    async def log_event(
        event_type: str,
        user_id: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        request_path: str | None = None,
        request_method: str | None = None,
        severity: str = "INFO",
        blocked: bool = False,
        rule_triggered: str | None = None,
        metadata: dict | None = None,
    ):
        from google.cloud import firestore

        log_data = {
            "event_type": event_type,
            "user_id": user_id,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "request_path": request_path,
            "request_method": request_method,
            "severity": severity,
            "blocked": blocked,
            "rule_triggered": rule_triggered,
            "metadata": metadata or {},
            "timestamp": firestore.SERVER_TIMESTAMP,
            "timestamp_utc": datetime.utcnow().isoformat(),
        }

        try:
            db.collection(SecurityEventService.COLLECTION).add(log_data)
            log_fn = logger.warning if severity in ("WARNING", "ERROR", "CRITICAL") else logger.info
            log_fn(
                "SECURITY_EVENT: %s | user=%s ip=%s severity=%s blocked=%s rule=%s",
                event_type, user_id or "?", ip_address or "?", severity, blocked, rule_triggered or "?",
            )
        except Exception as e:
            logger.error("Failed to write security event: %s", e)

    @staticmethod
    async def log_rate_limit_hit(
        ip_address: str,
        user_id: str | None = None,
        request_path: str | None = None,
        request_method: str | None = None,
        user_agent: str | None = None,
        rule: str | None = None,
    ):
        await SecurityEventService.log_event(
            event_type=SecurityEventService.RATE_LIMIT_EXCEEDED,
            user_id=user_id,
            ip_address=ip_address,
            user_agent=user_agent,
            request_path=request_path,
            request_method=request_method,
            severity="WARNING",
            blocked=True,
            rule_triggered=rule,
            metadata={"message": f"Rate limit hit on {request_path}"},
        )

    @staticmethod
    async def log_invalid_jwt(
        ip_address: str,
        token_prefix: str | None = None,
        request_path: str | None = None,
        error_detail: str | None = None,
    ):
        await SecurityEventService.log_event(
            event_type=SecurityEventService.INVALID_JWT,
            ip_address=ip_address,
            request_path=request_path,
            severity="WARNING",
            blocked=True,
            metadata={"token_prefix": token_prefix, "error": error_detail},
        )

    @staticmethod
    async def get_events(
        event_type: str | None = None,
        severity: str | None = None,
        user_id: str | None = None,
        limit: int = 100,
    ) -> list:
        query = db.collection(SecurityEventService.COLLECTION)

        if event_type:
            query = query.where(filter=FieldFilter("event_type", "==", event_type))
        if severity:
            query = query.where(filter=FieldFilter("severity", "==", severity))
        if user_id:
            query = query.where(filter=FieldFilter("user_id", "==", user_id))

        query = query.order_by("timestamp", direction="DESCENDING").limit(limit)

        docs = query.stream()
        return [{"id": doc.id, **doc.to_dict()} for doc in docs]
