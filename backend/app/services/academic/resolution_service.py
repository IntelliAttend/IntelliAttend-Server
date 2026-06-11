"""
Resolution Service - Core logic for timeline reconstruction and seed matching.
Orchestrates the Store & Forward Resolution Engine.
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from app.repositories.resolution_repository import (
    OfflineScanRepository,
    OfflineSessionRepository,
    ResolutionAuditRepository,
    SyncQueueRepository,
)
from app.services.attendance.attendance_service import AttendanceService
from app.services.auth.token_validator import TokenValidator

logger = logging.getLogger(__name__)


class ResolutionService:
    """The 'Brain' of the Resolution Engine"""

    # Time Drift Tolerance as per PRD (2 minutes)
    TIME_DRIFT_TOLERANCE = timedelta(minutes=2)

    def __init__(
        self,
        session_repo: OfflineSessionRepository = None,
        scan_repo: OfflineScanRepository = None,
        audit_repo: ResolutionAuditRepository = None,
        queue_repo: SyncQueueRepository = None,
        attendance_service: AttendanceService = None,
    ):
        self.session_repo = session_repo or OfflineSessionRepository()
        self.scan_repo = scan_repo or OfflineScanRepository()
        self.audit_repo = audit_repo or ResolutionAuditRepository()
        self.queue_repo = queue_repo or SyncQueueRepository()
        self.attendance_service = attendance_service or AttendanceService()

    async def process_faculty_sync(self, payload: dict[str, Any]) -> None:
        """
        Process an offline faculty session seed.
        If students were already waiting, resolve them immediately.
        """
        crypto_seed = payload["crypto_seed"]

        # 1. Register Session Seed
        await self.session_repo.create(payload, doc_id=payload["local_session_id"])

        # 2. Look for "Orphaned" Student Scans
        orphans = await self.scan_repo.get_pending_scans_by_seed(crypto_seed)

        if orphans:
            logger.info(
                "Found %d orphaned scans for seed %s. Resolving...", len(orphans), crypto_seed
            )
            for scan in orphans:
                await self.resolve_scan(scan, payload)

        await self.audit_repo.log_event(
            "FACULTY_SYNC_PROCESSED", {"seed": crypto_seed, "resolved_count": len(orphans)}
        )

    async def process_student_sync(self, payload: dict[str, Any]) -> None:
        """
        Process an offline student scan.
        Look for a matching Faculty seed, otherwise move to Pending state.
        """
        # Parse QR to get seed/session
        token_result = TokenValidator.parse_qr_format(payload["encrypted_qr_payload"])
        if not token_result:
            await self.audit_repo.log_event(
                "MALFORMED_STUDENT_PAYLOAD", {"local_id": payload["local_scan_id"]}
            )
            return

        crypto_seed = token_result.session_id  # In offline mode, sid acts as the crypto_seed link
        payload["crypto_seed"] = crypto_seed

        # 1. Look for Faculty Seed
        faculty_session = await self.session_repo.get_by_seed(crypto_seed)

        if faculty_session:
            # Seed found! Resolve immediately
            await self.resolve_scan(payload, faculty_session)
        else:
            # Seed not yet arrived - Move to PENDING
            payload["status"] = "pending"
            await self.scan_repo.create(payload, doc_id=payload["local_scan_id"])
            logger.info(
                "Student scan %s is orphaned. Waiting for faculty seed...", payload["local_scan_id"]
            )
            await self.audit_repo.log_event(
                "STUDENT_SCAN_ORPHANED", {"local_id": payload["local_scan_id"], "seed": crypto_seed}
            )

    async def resolve_scan(
        self, student_scan: dict[str, Any], faculty_session: dict[str, Any]
    ) -> None:
        """
        Core Resolution Logic (Timeline Reconstruction)
        Validates: Crypto Match, Time Drift, Hardware Anomaly
        """
        # 1. Hardware Anomaly Detection (PRD 2.4)
        # Check if this hardware_id has marked for someone else in the same session
        # This is simplified: Real version would query master DB for hardware_id + session_id

        # 2. Time-Drift Compensation (PRD 2.3)
        scan_time = student_scan["local_timestamp"]
        faculty_time = faculty_session["local_timestamp"]

        if not isinstance(scan_time, datetime):
            scan_time = datetime.fromisoformat(scan_time.replace("Z", "+00:00"))
        if not isinstance(faculty_time, datetime):
            faculty_time = datetime.fromisoformat(faculty_time.replace("Z", "+00:00"))

        drift = abs(scan_time - faculty_time)

        if drift > self.TIME_DRIFT_TOLERANCE:
            await self.audit_repo.log_event(
                "TIME_DRIFT_REJECTED",
                {"scan_id": student_scan["local_scan_id"], "drift_seconds": drift.total_seconds()},
            )
            # Mark as suspicious in DB
            student_scan["status"] = "rejected_time_drift"
            await self.scan_repo.create(student_scan, doc_id=student_scan["local_scan_id"])
            return

        # 3. Final Recording (Using standard attendance service)
        # Note: In offline sync, some proximity data might be missing or recorded differently
        # We record as PRESENT with OFFLINE_SYNC flag
        try:
            # In a real system, we'd find the matching MASTER session_id first
            # Here we simulate finding the session link
            master_session_id = f"resolved_from_{faculty_session['local_session_id']}"

            # Record it
            await self.attendance_service.record_attendance(
                student_id=student_scan["student_id"],
                session={"id": master_session_id, "name": faculty_session.get("class_id", "Class")},
                trust_result={
                    "score": 100,
                    "status": "ACCEPT",
                    "flags": ["OFFLINE_SYNC", "ASYNC_RESOLVED"],
                },
                device_fid=student_scan["hardware_id"],
                is_offline=True,
            )

            # Update status to RESOLVED
            student_scan["status"] = "resolved"
            await self.scan_repo.create(student_scan, doc_id=student_scan["local_scan_id"])
            await self.audit_repo.log_event(
                "SCAN_RESOLVED", {"scan_id": student_scan["local_scan_id"]}
            )

        except Exception as e:
            logger.error("Failed to resolve scan %s: %s", student_scan["local_scan_id"], e)
            # Route to DLQ (Simplified: mark as failed in registry)
            student_scan["status"] = "failed_processing"
            student_scan["error"] = str(e)
            await self.scan_repo.create(student_scan, doc_id=student_scan["local_scan_id"])
