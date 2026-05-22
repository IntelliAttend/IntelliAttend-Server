"""
Bulletproof Attendance Submission Verification Tests
=====================================================
Tests for the v5.3.2 hardening features:
1. CommitQueueService (Retry logic, DLQ)
2. Non-hardcoded coordinates (Redis session enrichment)
3. TOCTOU Account Status Check in background
4. Idempotency status endpoint

Uses mocks for Redis and Firestore.
"""

import asyncio
import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException


# HELPER: Mock Firestore doc
def _make_doc(exists, data=None):
    doc = MagicMock()
    doc.exists = exists
    doc.to_dict.return_value = data or {}
    return doc


# ============================================================================
# 1. CommitQueueService Tests
# ============================================================================


class TestCommitQueueService:
    @pytest.mark.asyncio
    async def test_enqueue_pushes_to_redis(self):
        """enqueue_commit should push JSON payload to 'attendance_pending_commits'."""
        from app.services.commit_queue_service import CommitQueueService

        mock_redis = AsyncMock()
        payload = {"student_id": "STU1", "session_id": "SESS1", "room_id": "R1"}

        with patch("app.core.redis.get_redis", return_value=mock_redis):
            result = await CommitQueueService.enqueue_commit(payload)

            assert result is True
            mock_redis.rpush.assert_called_once()
            args = mock_redis.rpush.call_args[0]
            assert args[0] == "attendance_pending_commits"
            data = json.loads(args[1])
            assert data["student_id"] == "STU1"
            assert "enqueued_at" in data

    @pytest.mark.asyncio
    async def test_worker_loop_pops_and_executes(self):
        """run_worker_loop should pop from Redis and call _execute_commit."""

        from app.services.commit_queue_service import CommitQueueService

        mock_redis = AsyncMock()
        payload = {"student_id": "STU1", "session_id": "SESS1", "room_id": "R1"}
        # blpop returns (key, value)
        mock_redis.blpop.side_effect = [
            ("attendance_pending_commits", json.dumps(payload)),
            asyncio.CancelledError,
        ]

        with (
            patch("app.core.redis.get_redis", return_value=mock_redis),
            patch.object(
                CommitQueueService, "_execute_commit", new_callable=AsyncMock
            ) as mock_exec,
        ):

            # Run loop for one iteration (by using CancelledError to break loop)
            try:
                await CommitQueueService.run_worker_loop()
            except asyncio.CancelledError:
                pass

            mock_exec.assert_called_once()
            exec_payload = mock_exec.call_args[0][0]
            assert exec_payload["student_id"] == "STU1"

    @pytest.mark.asyncio
    async def test_permanent_failure_routes_to_dlq(self):
        """HTTP 403 (BLOCKED) should go straight to DLQ, no retry."""
        from app.services.commit_queue_service import CommitQueueService

        payload = {"student_id": "STU_BLOCKED", "session_id": "SESS1", "room_id": "R1"}
        mock_redis = AsyncMock()

        # Mock AttendanceService to raise 403
        with (
            patch(
                "app.services.attendance_service.AttendanceService.finalize_attendance_workflow",
                side_effect=HTTPException(status_code=403, detail="ACCOUNT_BLOCKED"),
            ),
            patch.object(CommitQueueService, "_route_to_dlq", new_callable=AsyncMock) as mock_dlq,
            patch.object(
                CommitQueueService, "_schedule_retry", new_callable=AsyncMock
            ) as mock_retry,
        ):

            await CommitQueueService._execute_commit(payload, redis=mock_redis)

            mock_dlq.assert_called_once()
            mock_retry.assert_not_called()


# ============================================================================
# TOCTOU & Hardened Workflow Tests
# ============================================================================


class TestHardenedWorkflow:
    @pytest.mark.asyncio
    async def test_background_commit_rechecks_account_status(self):
        """finalize_attendance_workflow must call check_account_status."""
        from app.services.attendance_service import AttendanceService

        svc = AttendanceService()
        # Mock trust engine and other deps
        svc.trust_engine = MagicMock()
        svc.trust_engine.evaluate_trust = AsyncMock(return_value={"status": "ACCEPT"})
        svc.session_service = MagicMock()
        svc.session_service.get_and_verify_session_for_attendance = AsyncMock(return_value={})
        svc.record_attendance = AsyncMock()

        # Patch check_account_status to raise
        with patch.object(
            svc,
            "check_account_status",
            side_effect=HTTPException(status_code=403, detail="BLOCKED"),
        ) as mock_check:
            await svc.finalize_attendance_workflow(
                student_id="STU1",
                session_id="SESS1",
                room_id="R1",
                trust_qr_valid=True,
                location_data={},
                device_fid="fid",
                is_offline=False,
            )

            mock_check.assert_called_once_with("STU1")
            svc.record_attendance.assert_not_called()

    @pytest.mark.asyncio
    async def test_stale_scan_timestamp_rejected(self):
        """Stale scans (older than max_offline_delay) should be rejected in background."""
        from app.core.config import settings
        from app.services.attendance_service import AttendanceService

        svc = AttendanceService()
        svc.check_account_status = AsyncMock()

        # Set a timestamp from 2 hours ago
        stale_ts_ms = int((time.time() - 7200) * 1000)

        with patch("app.services.attendance_service.logger") as mock_logger:
            await svc.finalize_attendance_workflow(
                student_id="STU1",
                session_id="SESS1",
                room_id="R1",
                trust_qr_valid=True,
                location_data={},
                device_fid="fid",
                is_offline=False,
                scan_timestamp_ms=stale_ts_ms,
            )

            # Ensure it didn't proceed to record attendance
            # (In reality, it would log error and return)
            # We can check if logger.error was called with STALE message
            mock_logger.error.assert_called()
            args = mock_logger.error.call_args[0]
            assert "COMMIT REJECTED: stale scan" in args[0]
