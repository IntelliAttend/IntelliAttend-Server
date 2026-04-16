"""
Pending Scans Service - Orchestrates buffering and reconciliation of orphaned offline scans.

Scenario: A student's phone syncs their offline QR scan before the faculty's phone
uploads the session seed. Without this service, the server returns 404 and the scan
is permanently lost. This service buffers those scans and reconciles them when the
session eventually appears.
"""

import logging
from typing import Any

from app.repositories.pending_scans_repository import PendingScansRepository

logger = logging.getLogger(__name__)


class PendingScansService:
    """
    Service for managing orphaned offline scans.

    Lifecycle:
    1. buffer_scan() — stores payload when session doesn't exist yet
    2. reconcile_session() — replays buffered scans when session is created/ended
    3. cleanup_expired() — purges scans older than TTL (called by nightly job)
    """

    def __init__(
        self,
        pending_repo: PendingScansRepository = None,
    ):
        self.pending_repo = pending_repo or PendingScansRepository()

    async def buffer_scan(
        self,
        student_id: str,
        session_id: str,
        submission_payload: dict[str, Any],
    ) -> str:
        """
        Buffer an offline scan that arrived before its session exists.

        Args:
            student_id: The student who submitted the scan
            session_id: The session ID referenced by the scan
            submission_payload: The full AttendanceSubmissionRequest data

        Returns:
            The document ID of the buffered scan
        """
        scan_data = {
            "student_id": student_id,
            "session_id": session_id,
            "payload": submission_payload,
            "status": "pending",
        }

        doc_id = await self.pending_repo.store_pending_scan(scan_data)
        logger.info(
            "Buffered orphaned scan: student=%s, session=%s, doc=%s",
            student_id,
            session_id,
            doc_id,
        )
        return doc_id

    async def reconcile_session(self, session_id: str) -> int:
        """
        Attempt to reconcile all pending scans for a given session.

        Called as a background task when a session is created or ended.
        For each pending scan, replays the attendance submission through
        the normal attendance pipeline.

        Handles two distinct failure modes:
        - Session DELETED (document no longer exists in Firestore):
          Scans are permanently closed via mark_failed("SESSION_DELETED")
          so they never re-enter the retry queue.
        - Transient errors (network, DB blips):
          Scans remain "pending" and are retried on the next scheduled run.

        Args:
            session_id: The session to reconcile scans for

        Returns:
            Number of scans successfully reconciled
        """
        pending_scans = await self.pending_repo.get_pending_scans_for_session(
            session_id
        )

        if not pending_scans:
            return 0

        logger.info(
            "Reconciling %d pending scans for session %s",
            len(pending_scans),
            session_id,
        )

        # --- Pre-flight: check if the session document actually exists ---
        # A session can be in two "gone" states:
        #   • "ended"  — document exists, status="ended". Valid for offline sync.
        #   • "deleted"— document has been hard-deleted from Firestore.
        # For deleted sessions we must permanently close ALL pending scans now,
        # otherwise they will loop forever in the retry queue.
        from app.core.firebase import db as _firestore_db
        session_doc = await _firestore_db.collection("sessions").document(session_id).get()
        if not session_doc.exists:
            logger.warning(
                "Session %s has been deleted from Firestore. "
                "Permanently closing %d orphaned scan(s) with reason SESSION_DELETED.",
                session_id,
                len(pending_scans),
            )
            for scan in pending_scans:
                try:
                    await self.pending_repo.mark_failed(scan["id"], "SESSION_DELETED")
                except Exception as close_err:
                    logger.error(
                        "Failed to close orphaned scan %s for deleted session %s: %s",
                        scan["id"], session_id, close_err,
                    )
            return 0

        # --- Lazy imports to avoid circular dependencies ---
        from app.services.attendance_service import AttendanceService
        from app.services.device_service import DeviceService
        from app.services.session_service import SessionService

        session_service = SessionService()
        device_service = DeviceService()
        attendance_service = AttendanceService()

        reconciled_count = 0

        for scan in pending_scans:
            scan_id = scan["id"]
            payload = scan.get("payload", {})
            student_id = scan.get("student_id")

            try:
                # Re-validate session (it should exist now)
                session = await session_service.get_and_verify_session_for_attendance(
                    session_id,
                    payload.get("timestamp", 0),
                    True,  # is_offline
                )

                # Check for duplicates
                await attendance_service.check_for_duplicates(
                    student_id, session_id
                )

                # Verify device
                device_fingerprint = payload.get("device_fingerprint_hash", "")
                await device_service.verify_student_device(
                    student_id, device_fingerprint
                )

                # Validate QR token
                from app.utils.totp_validator import TOTPValidator

                session_secret = session.get("session_secret")
                qr_valid = False
                if session_secret:
                    qr_valid = TOTPValidator.validate_token(
                        secret=session_secret,
                        token=payload.get("qr_token", ""),
                        current_timestamp_ms=payload.get("timestamp", 0),
                    )

                if not qr_valid:
                    logger.warning(
                        "Reconciliation: QR invalid for scan %s, marking as failed",
                        scan_id,
                    )
                    await self.pending_repo.mark_failed(scan_id, "QR_INVALID")
                    continue

                # Build proximity data
                gps = payload.get("gps_coords", {})
                ble = payload.get("ble_signal", {})
                proximity_data = {
                    "gps": {
                        "latitude": gps.get("lat", 0),
                        "longitude": gps.get("lng", 0),
                        "accuracy": gps.get("acc", 0),
                    },
                    "wifi": {"bssid": payload.get("wifi_bssid", "")},
                    "ble": [
                        {"uuid": ble.get("uuid", ""), "rssi": ble.get("rssi", 0)}
                    ],
                }

                # Evaluate trust
                from app.services.trust_engine import TrustEngine

                trust_result = await TrustEngine.evaluate_trust(
                    qr_valid=qr_valid,
                    proximity_data=proximity_data,
                    expected_context={
                        "room_id": session.get("classroom_id")
                        or session.get("room_id"),
                        "latitude": session.get("expected_latitude")
                        or session.get("latitude"),
                        "longitude": session.get("expected_longitude")
                        or session.get("longitude"),
                    },
                )

                # Record attendance
                await attendance_service.record_attendance(
                    student_id=student_id,
                    session=session,
                    trust_result=trust_result,
                    location_data=proximity_data,
                    device_fid=device_fingerprint,
                    is_offline=True,
                )

                await self.pending_repo.mark_reconciled(scan_id)
                reconciled_count += 1

                logger.info(
                    "Reconciled scan %s for student %s in session %s",
                    scan_id,
                    student_id,
                    session_id,
                )

            except Exception as e:
                logger.error(
                    "Failed to reconcile scan %s: %s",
                    scan_id,
                    str(e),
                )
                # Transient error (network blip, DB timeout) — leave for next retry.
                continue

        logger.info(
            "Reconciliation complete for session %s: %d/%d scans reconciled",
            session_id,
            reconciled_count,
            len(pending_scans),
        )
        return reconciled_count

    async def cleanup_expired(self) -> int:
        """
        Delete all pending scans that have exceeded the TTL window.

        Called by the nightly maintenance job.

        Returns:
            Number of expired scans deleted
        """
        expired = await self.pending_repo.get_expired_scans()

        for scan in expired:
            await self.pending_repo.delete_pending_scan(scan["id"])
            logger.info(
                "Deleted expired pending scan: %s (student=%s, session=%s)",
                scan["id"],
                scan.get("student_id"),
                scan.get("session_id"),
            )

        return len(expired)
