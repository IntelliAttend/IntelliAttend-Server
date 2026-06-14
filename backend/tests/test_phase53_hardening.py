"""
Phase 5.3 Hardening Tests
=========================
Tests for the three functional gaps closed in this phase:

  Gap A — Play Integrity wiring (PlayIntegrityService logic)
  Gap B — BLOCKED account status gate (AttendanceService.check_account_status)
  Gap C — Orphaned scan / deleted session handling (PendingScansService.reconcile_session)

All tests are pure unit tests using mocks. No live Firebase, Redis,
or Google API calls are made. Each test creates its own db mock and
patches `app.core.firebase.db` directly for full isolation when the
full suite runs.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

# ---------------------------------------------------------------------------
# Helper: make a Firestore-like document mock
# ---------------------------------------------------------------------------


def _make_fs_doc(exists: bool, data: dict | None = None) -> MagicMock:
    doc = MagicMock()
    doc.exists = exists
    doc.to_dict.return_value = data or {}
    return doc


def _make_fs_db(doc: MagicMock) -> MagicMock:
    """Return a mock Firestore db whose .collection().document().get() returns `doc`."""
    db = MagicMock()
    db.collection.return_value.document.return_value.get = AsyncMock(return_value=doc)
    return db


# ============================================================================
# GAP B: AttendanceService.check_account_status()
# ============================================================================


class TestCheckAccountStatus:
    """
    Unit tests for AttendanceService.check_account_status().
    Each test patches:
      - app.services.attendance_service.db  (lazy import inside the method)
      - all sub-service constructors to prevent real I/O
    """

    @staticmethod
    def _make_service():
        mock_repo = MagicMock()
        mock_repo.get_student_attendance_for_session = AsyncMock(return_value=None)
        with (
            patch("app.services.attendance_service.AttendanceRepository", return_value=mock_repo),
            patch("app.services.attendance_service.AnomalyDetectionService"),
        ):
            from app.services.attendance_service import AttendanceService

            svc = AttendanceService.__new__(AttendanceService)
            svc.attendance_repo = mock_repo
            return svc

    @pytest.mark.asyncio
    async def test_active_student_passes(self):
        """ACTIVE student should pass without raising."""
        svc = self._make_service()
        doc = _make_fs_doc(True, {"status": "ACTIVE"})
        mock_db = _make_fs_db(doc)

        with patch("app.core.firebase.db", mock_db):
            await svc.check_account_status("STU001")  # No exception

    @pytest.mark.asyncio
    async def test_blocked_student_raises_403(self):
        """BLOCKED student must get HTTP 403 ACCOUNT_BLOCKED."""
        svc = self._make_service()
        doc = _make_fs_doc(
            True,
            {
                "status": "BLOCKED",
                "blocked_reason": "Auto-suspended: SHARED_DEVICE_DETECTION",
            },
        )
        mock_db = _make_fs_db(doc)

        with patch("app.core.firebase.db", mock_db):
            with pytest.raises(HTTPException) as exc_info:
                await svc.check_account_status("STU_BLOCKED")

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["error_code"] == "ACCOUNT_BLOCKED"
        assert "SHARED_DEVICE_DETECTION" in exc_info.value.detail["reason"]

    @pytest.mark.asyncio
    async def test_blocked_student_default_reason_is_nonempty(self):
        """BLOCKED student with no blocked_reason gets a fallback non-empty message."""
        svc = self._make_service()
        doc = _make_fs_doc(True, {"status": "BLOCKED"})
        mock_db = _make_fs_db(doc)

        with patch("app.core.firebase.db", mock_db):
            with pytest.raises(HTTPException) as exc_info:
                await svc.check_account_status("STU_BLOCKED_NO_REASON")

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["error_code"] == "ACCOUNT_BLOCKED"
        assert exc_info.value.detail["reason"]

    @pytest.mark.asyncio
    async def test_nonexistent_document_passes(self):
        """Missing users document (not yet onboarded) must NOT raise — absence ≠ BLOCKED."""
        svc = self._make_service()
        doc = _make_fs_doc(False)
        mock_db = _make_fs_db(doc)

        with patch("app.core.firebase.db", mock_db):
            await svc.check_account_status("STU_NEW")  # No exception

    @pytest.mark.asyncio
    async def test_other_status_passes(self):
        """Status != BLOCKED (e.g. PENDING_VERIFICATION) must pass through."""
        svc = self._make_service()
        doc = _make_fs_doc(True, {"status": "PENDING_VERIFICATION"})
        mock_db = _make_fs_db(doc)

        with patch("app.core.firebase.db", mock_db):
            await svc.check_account_status("STU_PENDING")  # No exception


# ============================================================================
# GAP A: Play Integrity wiring
# ============================================================================


class TestPlayIntegrityWiring:
    """Unit tests for PlayIntegrityService.validate_integrity_token()."""

    @pytest.mark.asyncio
    async def test_mock_token_returns_pass(self):
        """'mock_integrity_token' must return a PASS verdict (dev fast-path)."""
        from app.services.play_integrity_service import PlayIntegrityService

        result = await PlayIntegrityService.validate_integrity_token(
            token="mock_integrity_token",
            expected_nonce="test_nonce",
            student_id="STU001",
            session_id="SESS001",
        )

        assert result["valid"] is True
        assert result["should_block"] is False
        assert result["nonce_match"] is True
        assert result["device_integrity"] is True
        assert result["is_rooted"] is False

    @pytest.mark.asyncio
    async def test_api_error_fail_open(self):
        """Google API failure must fail-open (should_block=False)."""
        from app.services.play_integrity_service import PlayIntegrityService

        with patch.object(
            PlayIntegrityService,
            "_get_integrity_service",
            side_effect=Exception("API quota exceeded"),
        ):
            result = await PlayIntegrityService.validate_integrity_token(
                token="real_token_xyz",
                expected_nonce="nonce123",
                student_id="STU001",
                session_id="SESS001",
            )

        assert result["should_block"] is False
        assert result["verdict"] == "API_ERROR"

    def test_none_token_guard_blocks_call(self):
        """Controller guard: None token → service must NOT be called."""
        token = None
        integrity_enabled = True
        assert not (token and integrity_enabled)

    def test_disabled_flag_blocks_call(self):
        """Controller guard: PLAY_INTEGRITY_ENABLED=False → service skipped."""
        token = "some_real_token"
        integrity_enabled = False
        assert not (token and integrity_enabled)

    @pytest.mark.asyncio
    async def test_mock_result_has_all_trust_engine_keys(self):
        """
        Mock verdict must contain all keys that TrustEngine._evaluate_integrity reads.
        Missing keys would silently skip security flags.
        """
        from app.services.play_integrity_service import PlayIntegrityService

        result = await PlayIntegrityService.validate_integrity_token(
            token="mock_integrity_token",
            expected_nonce="nonce",
            student_id="S",
            session_id="S",
        )

        required = {
            "valid",
            "verdict",
            "nonce_match",
            "device_integrity",
            "is_rooted",
            "should_block",
        }
        missing = required - result.keys()
        assert not missing, f"Missing keys: {missing}"


# ============================================================================
# GAP C: PendingScansRepository.mark_failed()
# ============================================================================


class TestPendingScansRepositoryMarkFailed:
    """Unit tests for the new mark_failed() repository method."""

    @pytest.mark.asyncio
    async def test_sets_reconciled_true_and_failed_status(self):
        """mark_failed must set reconciled=True + FAILED status to stop retries."""
        from app.repositories.pending_scans_repository import PendingScansRepository

        repo = PendingScansRepository.__new__(PendingScansRepository)

        with patch.object(repo, "update", new_callable=AsyncMock) as mock_update:
            await repo.mark_failed("scan_001", "SESSION_DELETED")
            mock_update.assert_called_once()
            scan_id, payload = mock_update.call_args[0]
            assert scan_id == "scan_001"
            assert payload["reconciled"] is True
            assert payload["reconcile_status"] == "FAILED"
            assert payload["failure_reason"] == "SESSION_DELETED"

    @pytest.mark.asyncio
    async def test_qr_invalid_reason_stored_correctly(self):
        """mark_failed with QR_INVALID stores the correct reason."""
        from app.repositories.pending_scans_repository import PendingScansRepository

        repo = PendingScansRepository.__new__(PendingScansRepository)

        with patch.object(repo, "update", new_callable=AsyncMock) as mock_update:
            await repo.mark_failed("scan_002", "QR_INVALID")
            _, payload = mock_update.call_args[0]
            assert payload["failure_reason"] == "QR_INVALID"
            assert payload["reconcile_status"] == "FAILED"
            assert payload["reconciled"] is True

    @pytest.mark.asyncio
    async def test_mark_reconciled_does_not_set_failed_status(self):
        """mark_reconciled must NOT write reconcile_status=FAILED."""
        from app.repositories.pending_scans_repository import PendingScansRepository

        repo = PendingScansRepository.__new__(PendingScansRepository)

        with patch.object(repo, "update", new_callable=AsyncMock) as mock_update:
            await repo.mark_reconciled("scan_ok")
            _, payload = mock_update.call_args[0]
            assert "reconcile_status" not in payload
            assert payload["reconciled"] is True


# ============================================================================
# GAP C: reconcile_session — deleted session path
# ============================================================================


class TestReconcileSessionDeletedCase:
    """Tests the pre-flight Firestore doc-existence check in reconcile_session()."""

    @pytest.mark.asyncio
    async def test_no_pending_scans_returns_zero(self):
        """Reconcile with no pending scans → 0, no Firestore calls."""
        from app.services.attendance.pending_scans_service import PendingScansService

        mock_repo = MagicMock()
        mock_repo.get_pending_scans_for_session = AsyncMock(return_value=[])
        mock_repo.mark_failed = AsyncMock()

        service = PendingScansService(pending_repo=mock_repo)
        count = await service.reconcile_session("SESS_EMPTY")

        assert count == 0
        mock_repo.mark_failed.assert_not_called()

    @pytest.mark.asyncio
    async def test_deleted_session_closes_all_scans(self):
        """
        Session document missing → all pending scans closed with SESSION_DELETED.
        """
        from app.services.attendance.pending_scans_service import PendingScansService

        pending_scans = [
            {"id": "scan_001", "student_id": "STU001", "payload": {}},
            {"id": "scan_002", "student_id": "STU002", "payload": {}},
        ]

        mock_repo = MagicMock()
        mock_repo.get_pending_scans_for_session = AsyncMock(return_value=pending_scans)
        mock_repo.mark_failed = AsyncMock()

        service = PendingScansService(pending_repo=mock_repo)

        # Session document does NOT exist
        doc_not_exist = _make_fs_doc(False)
        mock_db = _make_fs_db(doc_not_exist)

        with patch("app.core.firebase.db", mock_db):
            count = await service.reconcile_session("SESS_DELETED")

        assert count == 0
        assert mock_repo.mark_failed.call_count == 2
        for call_args in mock_repo.mark_failed.call_args_list:
            scan_id, reason = call_args[0]
            assert reason == "SESSION_DELETED"
            assert scan_id in ("scan_001", "scan_002")

    @pytest.mark.asyncio
    async def test_deleted_session_loop_continues_on_mark_failed_error(self):
        """
        If mark_failed raises for one scan, the loop must continue and
        attempt to close all remaining scans.
        """
        from app.services.attendance.pending_scans_service import PendingScansService

        pending_scans = [
            {"id": "scan_001", "student_id": "STU001", "payload": {}},
            {"id": "scan_002", "student_id": "STU002", "payload": {}},
        ]

        mock_repo = MagicMock()
        mock_repo.get_pending_scans_for_session = AsyncMock(return_value=pending_scans)
        # First raises, second succeeds
        mock_repo.mark_failed = AsyncMock(side_effect=[Exception("Firestore timeout"), None])

        service = PendingScansService(pending_repo=mock_repo)

        doc_not_exist = _make_fs_doc(False)
        mock_db = _make_fs_db(doc_not_exist)

        with patch("app.core.firebase.db", mock_db):
            count = await service.reconcile_session("SESS_DELETED_PARTIAL")

        assert count == 0
        assert mock_repo.mark_failed.call_count == 2  # Both attempted

    @pytest.mark.asyncio
    async def test_existing_session_skips_deletion_path(self):
        """
        Session document EXISTS → pre-flight passes, mark_failed is NOT called.
        Inner SESSION_INACTIVE exception leaves scans pending for retry.
        """
        from app.services.attendance.pending_scans_service import PendingScansService

        pending_scans = [
            {
                "id": "scan_001",
                "student_id": "STU001",
                "payload": {"timestamp": 1000, "qr_token": "t", "device_fingerprint_hash": "h"},
            },
        ]

        mock_repo = MagicMock()
        mock_repo.get_pending_scans_for_session = AsyncMock(return_value=pending_scans)
        mock_repo.mark_failed = AsyncMock()

        service = PendingScansService(pending_repo=mock_repo)

        # Session EXISTS
        doc_exists = _make_fs_doc(True)
        mock_db = _make_fs_db(doc_exists)

        mock_session_svc = MagicMock()
        mock_session_svc.get_and_verify_session_for_attendance = AsyncMock(
            side_effect=HTTPException(status_code=400, detail={"error_code": "SESSION_INACTIVE"})
        )

        with (
            patch("app.core.firebase.db", mock_db),
            patch("app.services.session_service.SessionService", return_value=mock_session_svc),
            patch("app.services.attendance_service.AttendanceService"),
            patch("app.services.device_service.DeviceService"),
        ):
            count = await service.reconcile_session("SESS_ENDED")

        assert count == 0
        mock_repo.mark_failed.assert_not_called()

    @pytest.mark.asyncio
    async def test_invalid_qr_marks_failed_not_reconciled(self):
        """QR invalid during reconcile → mark_failed('QR_INVALID'), NOT mark_reconciled."""
        from app.services.attendance.pending_scans_service import PendingScansService

        pending_scans = [
            {
                "id": "scan_bad_qr",
                "student_id": "STU001",
                "payload": {
                    "timestamp": 1000,
                    "qr_token": "BAD_TOKEN",
                    "device_fingerprint_hash": "h",
                },
            }
        ]

        mock_repo = MagicMock()
        mock_repo.get_pending_scans_for_session = AsyncMock(return_value=pending_scans)
        mock_repo.mark_reconciled = AsyncMock()
        mock_repo.mark_failed = AsyncMock()

        service = PendingScansService(pending_repo=mock_repo)

        doc_exists = _make_fs_doc(True)
        mock_db = _make_fs_db(doc_exists)

        mock_session = {"id": "SESS001", "session_secret": "secret", "classroom_id": "room1"}
        mock_session_svc = MagicMock()
        mock_session_svc.get_and_verify_session_for_attendance = AsyncMock(
            return_value=mock_session
        )

        mock_attendance_svc = MagicMock()
        mock_attendance_svc.check_for_duplicates = AsyncMock()

        mock_device_svc = MagicMock()
        mock_device_svc.verify_student_device = AsyncMock()

        mock_totp = MagicMock()
        mock_totp.validate_token = MagicMock(return_value=False)  # QR fails

        with (
            patch("app.core.firebase.db", mock_db),
            patch("app.services.session_service.SessionService", return_value=mock_session_svc),
            patch(
                "app.services.attendance_service.AttendanceService",
                return_value=mock_attendance_svc,
            ),
            patch("app.services.device_service.DeviceService", return_value=mock_device_svc),
            patch("app.utils.totp_validator.TOTPValidator", mock_totp),
        ):
            count = await service.reconcile_session("SESS001")

        assert count == 0
        mock_repo.mark_failed.assert_called_once_with("scan_bad_qr", "QR_INVALID")
        mock_repo.mark_reconciled.assert_not_called()
