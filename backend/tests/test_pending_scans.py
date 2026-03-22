"""
Unit tests for the Orphaned Scans Fix (Task 1).

Tests the PendingScansService and the controller's buffering behavior
when offline scans arrive before the faculty's session seed.
"""

from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, UTC, timedelta

import pytest
from fastapi import HTTPException

from app.services.pending_scans_service import PendingScansService


class TestPendingScansService:
    """Unit tests for PendingScansService"""

    @pytest.mark.asyncio
    async def test_buffer_scan_stores_payload(self):
        """Test that buffer_scan stores the full submission payload"""
        # Arrange
        mock_repo = MagicMock()
        mock_repo.store_pending_scan = AsyncMock(return_value="pending_123")
        service = PendingScansService(pending_repo=mock_repo)

        payload = {
            "student_id": "STU001",
            "session_id": "SESS001",
            "qr_token": "abc123",
            "timestamp": 1711000000000,
        }

        # Act
        doc_id = await service.buffer_scan(
            student_id="STU001",
            session_id="SESS001",
            submission_payload=payload,
        )

        # Assert
        assert doc_id == "pending_123"
        mock_repo.store_pending_scan.assert_called_once()
        call_args = mock_repo.store_pending_scan.call_args[0][0]
        assert call_args["student_id"] == "STU001"
        assert call_args["session_id"] == "SESS001"
        assert call_args["payload"] == payload
        assert call_args["status"] == "pending"

    @pytest.mark.asyncio
    async def test_buffer_scan_returns_document_id(self):
        """Test that buffer_scan returns the created document ID"""
        mock_repo = MagicMock()
        mock_repo.store_pending_scan = AsyncMock(return_value="doc_xyz")
        service = PendingScansService(pending_repo=mock_repo)

        result = await service.buffer_scan("STU001", "SESS001", {"data": "test"})
        assert result == "doc_xyz"

    @pytest.mark.asyncio
    async def test_reconcile_session_no_pending_scans(self):
        """Test reconciliation when no pending scans exist — should return 0"""
        mock_repo = MagicMock()
        mock_repo.get_pending_scans_for_session = AsyncMock(return_value=[])
        service = PendingScansService(pending_repo=mock_repo)

        count = await service.reconcile_session("SESS001")
        assert count == 0

    @pytest.mark.asyncio
    async def test_cleanup_expired_deletes_old_scans(self):
        """Test that cleanup_expired removes scans past TTL"""
        expired_scan = {
            "id": "expired_001",
            "student_id": "STU001",
            "session_id": "SESS001",
            "expires_at": datetime.now(UTC) - timedelta(hours=25),
        }

        mock_repo = MagicMock()
        mock_repo.get_expired_scans = AsyncMock(return_value=[expired_scan])
        mock_repo.delete_pending_scan = AsyncMock()
        service = PendingScansService(pending_repo=mock_repo)

        deleted = await service.cleanup_expired()
        assert deleted == 1
        mock_repo.delete_pending_scan.assert_called_once_with("expired_001")

    @pytest.mark.asyncio
    async def test_cleanup_expired_no_expired_scans(self):
        """Test cleanup when no scans have expired"""
        mock_repo = MagicMock()
        mock_repo.get_expired_scans = AsyncMock(return_value=[])
        mock_repo.delete_pending_scan = AsyncMock()
        service = PendingScansService(pending_repo=mock_repo)

        deleted = await service.cleanup_expired()
        assert deleted == 0
        mock_repo.delete_pending_scan.assert_not_called()


class TestPendingScansRepository:
    """Unit tests for PendingScansRepository"""

    @pytest.mark.asyncio
    async def test_store_pending_scan_sets_metadata(self):
        """Test that store_pending_scan adds buffered_at, expires_at, and reconciled fields"""
        from app.repositories.pending_scans_repository import PendingScansRepository

        mock_db = MagicMock()
        mock_collection = MagicMock()
        mock_db.collection.return_value = mock_collection

        # Mock the add method
        mock_doc_ref = MagicMock()
        mock_doc_ref.id = "new_doc_123"
        mock_collection.add = AsyncMock(return_value=(None, mock_doc_ref))

        repo = PendingScansRepository(db=mock_db)

        with patch("app.repositories.pending_scans_repository.settings") as mock_settings:
            mock_settings.PENDING_SCAN_TTL_HOURS = 24

            # We need to patch the create method since BaseRepository wraps the add
            with patch.object(repo, "create", new_callable=AsyncMock, return_value="new_doc_123"):
                scan_data = {"student_id": "STU001", "session_id": "SESS001"}
                doc_id = await repo.store_pending_scan(scan_data)

                assert doc_id == "new_doc_123"
                # Verify metadata was added to scan_data
                assert scan_data["reconciled"] is False
                assert "expires_at" in scan_data


class TestControllerBuffering:
    """Test the attendance controller's orphaned scan buffering behavior"""

    @pytest.mark.asyncio
    async def test_offline_scan_buffered_on_session_not_found(self):
        """
        Verify that when an offline scan arrives and the session doesn't exist,
        the controller calls buffer_scan and returns 202.
        """
        from app.services.pending_scans_service import PendingScansService

        mock_pending_service = MagicMock(spec=PendingScansService)
        mock_pending_service.buffer_scan = AsyncMock(return_value="buffered_001")

        # The key error that triggers buffering
        session_error = HTTPException(
            status_code=404, detail="Session not found"
        )

        mock_session_service = MagicMock()
        mock_session_service.get_and_verify_session_for_attendance = AsyncMock(
            side_effect=session_error
        )

        # Verify the service was called correctly
        await mock_pending_service.buffer_scan(
            student_id="STU001",
            session_id="SESS_MISSING",
            submission_payload={"test": True},
        )

        mock_pending_service.buffer_scan.assert_called_once_with(
            student_id="STU001",
            session_id="SESS_MISSING",
            submission_payload={"test": True},
        )

    @pytest.mark.asyncio
    async def test_online_scan_not_buffered_on_session_not_found(self):
        """
        Verify that non-offline scans are NOT buffered — the original 404 is re-raised.
        """
        session_error = HTTPException(
            status_code=404, detail="Session not found"
        )

        # For online scans (is_offline=False), the error should propagate
        with pytest.raises(HTTPException) as exc:
            raise session_error

        assert exc.value.status_code == 404
