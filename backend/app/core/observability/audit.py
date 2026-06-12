import logging
from datetime import datetime, timedelta, timezone

from google.cloud.firestore import SERVER_TIMESTAMP

from app.core.firebase import db
from app.core.observability.log_config import request_trace_id

logger = logging.getLogger(__name__)


class AttendanceAuditService:
    COLLECTION = "attendance_audit"

    @staticmethod
    async def log_mutation(
        student_id: str,
        session_id: str,
        action: str,
        marked_by: str | None = None,
        marked_by_role: str | None = None,
        old_status: str | None = None,
        new_status: str | None = None,
        device_id: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        gate_results: dict | None = None,
        scan_evidence: dict | None = None,
        reason: str | None = None,
    ):
        entry = {
            "student_id": student_id,
            "session_id": session_id,
            "action": action,
            "marked_by": marked_by,
            "marked_by_role": marked_by_role,
            "old_status": old_status,
            "new_status": new_status,
            "device_id": device_id,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "gate_results": gate_results or {},
            "scan_evidence": scan_evidence or {},
            "reason": reason,
            "trace_id": request_trace_id.get() or "no-trace",
            "timestamp": SERVER_TIMESTAMP,
            "timestamp_utc": datetime.utcnow().isoformat(),
            "timestamp_ist": (datetime.now(timezone(timedelta(hours=5, minutes=30)))).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
        }

        try:
            _, doc_ref = await db.collection(AttendanceAuditService.COLLECTION).add(entry)
            logger.info(
                "ATTENDANCE_AUDIT: %s | student=%s session=%s by=%s id=%s",
                action, student_id, session_id, marked_by or "system", doc_ref.id,
            )
            return doc_ref.id
        except Exception as e:
            logger.critical("FAILED TO WRITE ATTENDANCE AUDIT LOG: %s", e)
            return None

    @staticmethod
    async def get_student_history(
        student_id: str, limit: int = 100, session_id: str | None = None
    ) -> list:
        from google.cloud.firestore import FieldFilter

        query = db.collection(AttendanceAuditService.COLLECTION).where(
            filter=FieldFilter("student_id", "==", student_id)
        )
        if session_id:
            query = query.where(filter=FieldFilter("session_id", "==", session_id))
        query = query.order_by("timestamp", direction="DESCENDING").limit(limit)

        docs = query.stream()
        return [{"id": doc.id, **doc.to_dict()} for doc in docs]
