"""
Unit tests for refactored services
Tests SessionService, DeviceService, and AttendanceService
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.services.attendance_service import AttendanceService
from app.services.device_service import DeviceService
from app.services.session_service import SessionService


class TestSessionService:
    """Unit tests for SessionService"""

    @pytest.mark.asyncio
    async def test_get_session_details_success(self):
        """Test successful session retrieval"""
        # Arrange
        mock_repo = MagicMock()
        mock_repo.get_total_present_count = AsyncMock(return_value=10)
        
        mock_active_repo = MagicMock()
        mock_active_repo.get_live_session = AsyncMock(return_value={"id": "session123", "status": "active"})
        
        service = SessionService(session_repo=mock_repo, active_session_repo=mock_active_repo)

        # Act
        session = await service.get_session_details("session123")

        # Assert
        assert session["status"] == "active"
        mock_active_repo.get_live_session.assert_called_with("session123")


class TestDeviceService:
    """Unit tests for DeviceService"""

    @pytest.mark.asyncio
    async def test_verify_student_device_success(self):
        """Test successful device verification"""
        # Arrange
        mock_repo = MagicMock()
        # Mock get_by_id for account status check and fingerprint retrieval
        mock_repo.get_by_id = AsyncMock(
            return_value={
                "device_fingerprint": "mock_hash",  # Changed from registered_device_fingerprint
                "account_status": "ACTIVE",
            }
        )
        mock_repo.update = AsyncMock()
        service = DeviceService(student_repo=mock_repo)

        # Act
        # Note: verify_student_device raises exception if invalid, returns None if valid
        await service.verify_student_device("student123", "mock_hash")

        # Assert
        mock_repo.get_by_id.assert_called()

    @pytest.mark.asyncio
    async def test_verify_student_device_failure(self):
        """Test failed device verification"""
        # Arrange
        mock_repo = MagicMock()
        mock_repo.get_by_id = AsyncMock(
            return_value={"device_fingerprint": "other_hash", "account_status": "ACTIVE"}
        )
        mock_repo.update = AsyncMock()
        service = DeviceService(student_repo=mock_repo)

        # Act & Assert
        with pytest.raises(HTTPException) as exc:
            await service.verify_student_device("student123", "mismatch_hash")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_student_reset_requires_admin(self):
        """Test that non-admin cannot reset a student's device"""
        mock_repo = MagicMock()
        mock_repo.update = AsyncMock()
        service = DeviceService(student_repo=mock_repo)

        with pytest.raises(HTTPException) as exc:
            await service.request_device_reset_with_role(
                target_user_id="student123",
                target_user_role="student",
                actor_id="faculty456",
                actor_role="faculty",
            )
        assert exc.value.status_code == 403
        assert exc.value.detail["error_code"] == "RESET_UNAUTHORIZED"

    @pytest.mark.asyncio
    async def test_admin_can_reset_student(self):
        """Test that admin can reset a student's device"""
        mock_repo = MagicMock()
        mock_repo.update = AsyncMock()
        service = DeviceService(student_repo=mock_repo)

        result = await service.request_device_reset_with_role(
            target_user_id="student123",
            target_user_role="student",
            actor_id="admin001",
            actor_role="admin",
        )
        assert result["status"] == "PENDING_RESET"
        assert result["authorized_by"] == "admin001"
        mock_repo.update.assert_called_once()

    @pytest.mark.asyncio
    async def test_faculty_can_self_reset(self):
        """Test that faculty can reset their own device"""
        mock_repo = MagicMock()
        mock_repo.update = AsyncMock()
        service = DeviceService(student_repo=mock_repo)

        result = await service.request_device_reset_with_role(
            target_user_id="faculty456",
            target_user_role="faculty",
            actor_id="faculty456",
            actor_role="faculty",
        )
        assert result["status"] == "PENDING_RESET"
        assert result["target_user_id"] == "faculty456"

    @pytest.mark.asyncio
    async def test_faculty_cannot_reset_other_faculty(self):
        """Test that a faculty member cannot reset another faculty member's device"""
        mock_repo = MagicMock()
        mock_repo.update = AsyncMock()
        service = DeviceService(student_repo=mock_repo)

        with pytest.raises(HTTPException) as exc:
            await service.request_device_reset_with_role(
                target_user_id="faculty789",
                target_user_role="faculty",
                actor_id="faculty456",
                actor_role="faculty",
            )
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_student_cannot_self_reset(self):
        """Test that a student cannot reset their own device"""
        mock_repo = MagicMock()
        mock_repo.update = AsyncMock()
        service = DeviceService(student_repo=mock_repo)

        with pytest.raises(HTTPException) as exc:
            await service.request_device_reset_with_role(
                target_user_id="student123",
                target_user_role="student",
                actor_id="student123",
                actor_role="student",
            )
        assert exc.value.status_code == 403


class TestAttendanceService:
    """Unit tests for AttendanceService"""

    @pytest.mark.asyncio
    async def test_check_for_duplicates_no_duplicate(self):
        """Test no duplicate attendance"""
        # Arrange
        mock_repo = MagicMock()
        mock_repo.get_student_attendance_for_session = AsyncMock(return_value=None)
        service = AttendanceService(attendance_repo=mock_repo)

        # Act
        await service.check_for_duplicates("student123", "session123")

        # Assert
        mock_repo.get_student_attendance_for_session.assert_called_with("student123", "session123")

    @pytest.mark.asyncio
    async def test_record_attendance_success(self):
        """Test successful attendance recording"""
        # Arrange
        mock_repo = MagicMock()
        mock_repo.create_attendance_record = AsyncMock(return_value="record123")
        mock_repo.get_student_attendance_for_session = AsyncMock(return_value=None)
        service = AttendanceService(attendance_repo=mock_repo)

        session = {"id": "session123", "name": "Test Session"}  # Changed 'session_id' to 'id'
        trust_result = {"score": 80, "status": "ACCEPT", "breakdown": {}, "flags": []}

        # Mock anomaly service to avoid DB calls
        with patch(
            "app.services.anomaly_detection_service.AnomalyDetectionService.analyze_submission",
            new_callable=AsyncMock,
        ) as mock_anomaly:
            mock_anomaly.return_value = []

            # Act
            # Patch the source db to handle the local import in attendance_service.py
            with patch("app.core.firebase.db") as mock_firestore_db:
                # Setup recursive/chainable mock to make .set() awaitable
                mock_firestore_db.collection.return_value = mock_firestore_db
                mock_firestore_db.document.return_value = mock_firestore_db
                mock_firestore_db.set = AsyncMock()

                record = await service.record_attendance("student123", session, trust_result)

            # Assert
            assert record["id"] == "record123"
            assert record["status"] == "present"
            mock_repo.create_attendance_record.assert_called()
