"""
Security Audit Service
Logs all security-related events for device binding and attendance
"""

import logging
from datetime import datetime

from google.cloud import firestore
from google.cloud.firestore import FieldFilter

from app.core.firebase import db

logger = logging.getLogger(__name__)


class SecurityAuditService:
    """
    Centralized security event logging service
    Provides immutable audit trail for compliance and forensics
    """

    # Event type constants
    DEVICE_REGISTERED = "DEVICE_REGISTERED"
    DEVICE_CHANGE_REQUESTED = "DEVICE_CHANGE_REQUESTED"
    DEVICE_CHANGE_APPROVED = "DEVICE_CHANGE_APPROVED"
    DEVICE_CHANGE_REJECTED = "DEVICE_CHANGE_REJECTED"
    DEVICE_CHANGE_AUTO_APPROVED = "DEVICE_CHANGE_AUTO_APPROVED"
    DEVICE_MISMATCH_DETECTED = "DEVICE_MISMATCH_DETECTED"
    ROOTED_DEVICE_DETECTED = "ROOTED_DEVICE_DETECTED"
    INTEGRITY_CHECK_FAILED = "INTEGRITY_CHECK_FAILED"
    ATTENDANCE_SUBMITTED = "ATTENDANCE_SUBMITTED"
    ATTENDANCE_REJECTED = "ATTENDANCE_REJECTED"

    @staticmethod
    async def log_event(
        event_type: str,
        student_id: str | None = None,
        metadata: dict | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        severity: str = "INFO",
    ):
        """
        Log a security event

        Args:
            event_type: Type of security event (use constants above)
            student_id: Student ID if applicable
            metadata: Additional context data
            ip_address: Client IP address
            user_agent: Client user agent string
            severity: INFO | WARNING | ERROR | CRITICAL
        """
        log_data = {
            "event_type": event_type,
            "student_id": student_id,
            "metadata": metadata or {},
            "ip_address": ip_address,
            "user_agent": user_agent,
            "severity": severity,
            "timestamp": firestore.SERVER_TIMESTAMP,
            "logged_at_utc": datetime.utcnow().isoformat(),
        }

        # Write to security_logs collection
        await db.collection("security_logs").add(log_data)

        # Also log to console for immediate debugging
        logger.warning(
            "SECURITY EVENT: %s | Student: %s | Severity: %s", event_type, student_id, severity
        )
        if metadata:
            logger.warning("Metadata: %s", metadata)

    @staticmethod
    async def log_device_mismatch(
        student_id: str,
        provided_fingerprint_hash: str,
        registered_fingerprint_hash: str,
        session_id: str | None = None,
        ip_address: str | None = None,
    ):
        """Log device mismatch event (convenience method)"""
        await SecurityAuditService.log_event(
            event_type=SecurityAuditService.DEVICE_MISMATCH_DETECTED,
            student_id=student_id,
            metadata={
                "provided_device": provided_fingerprint_hash,
                "registered_device": registered_fingerprint_hash,
                "session_id": session_id,
            },
            ip_address=ip_address,
            severity="WARNING",
        )

    @staticmethod
    async def log_rooted_device(
        student_id: str,
        device_fingerprint_hash: str,
        context: str,
        blocked: bool,
        ip_address: str | None = None,
    ):
        """Log rooted device detection"""
        await SecurityAuditService.log_event(
            event_type=SecurityAuditService.ROOTED_DEVICE_DETECTED,
            student_id=student_id,
            metadata={
                "device_fingerprint": device_fingerprint_hash,
                "context": context,  # "regular_class" | "exam" | "assessment"
                "blocked": blocked,
            },
            ip_address=ip_address,
            severity="WARNING" if blocked else "INFO",
        )

    @staticmethod
    async def log_integrity_failure(
        student_id: str,
        verdict: str,
        nonce_match: bool,
        session_id: str | None = None,
        ip_address: str | None = None,
    ):
        """Log Play Integrity check failure"""
        await SecurityAuditService.log_event(
            event_type=SecurityAuditService.INTEGRITY_CHECK_FAILED,
            student_id=student_id,
            metadata={"verdict": verdict, "nonce_match": nonce_match, "session_id": session_id},
            ip_address=ip_address,
            severity="ERROR",
        )

    @staticmethod
    async def log_attendance_result(
        student_id: str,
        session_id: str,
        success: bool,
        error_code: str | None = None,
        device_fingerprint_hash: str | None = None,
        ip_address: str | None = None,
    ):
        """Log attendance submission result"""
        event_type = (
            SecurityAuditService.ATTENDANCE_SUBMITTED
            if success
            else SecurityAuditService.ATTENDANCE_REJECTED
        )

        await SecurityAuditService.log_event(
            event_type=event_type,
            student_id=student_id,
            metadata={
                "session_id": session_id,
                "success": success,
                "error_code": error_code,
                "device_fingerprint": device_fingerprint_hash,
            },
            ip_address=ip_address,
            severity="INFO" if success else "WARNING",
        )

    @staticmethod
    async def get_student_security_logs(student_id: str, limit: int = 50) -> list:
        """Retrieve security logs for a specific student"""
        logs_ref = (
            db.collection("security_logs")
            .where(filter=FieldFilter("student_id", "==", student_id))
            .order_by("timestamp", direction=firestore.Query.DESCENDING)
            .limit(limit)
        )

        docs = logs_ref.stream()
        return [{"id": doc.id, **doc.to_dict()} for doc in docs]

    @staticmethod
    async def get_recent_security_events(
        event_type: str | None = None, severity: str | None = None, limit: int = 100
    ) -> list:
        """Retrieve recent security events with optional filters"""
        query = db.collection("security_logs")

        if event_type:
            query = query.where(filter=FieldFilter("event_type", "==", event_type))

        if severity:
            query = query.where(filter=FieldFilter("severity", "==", severity))

        query = query.order_by("timestamp", direction=firestore.Query.DESCENDING).limit(limit)

        docs = query.stream()
        return [{"id": doc.id, **doc.to_dict()} for doc in docs]
