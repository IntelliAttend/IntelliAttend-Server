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
        mock_repo.get_by_id = AsyncMock(return_value={"id": "session123", "status": "active"})
        service = SessionService(session_repo=mock_repo)

        # Act
        session = await service.get_session_details("session123")

        # Assert
        assert session["status"] == "active"
        mock_repo.get_by_id.assert_called_with("session123")


class TestDeviceService:
    """Unit tests for DeviceService"""

    @pytest.mark.asyncio
    async def test_verify_student_device_success(self):
        """Test successful device verification"""
        # Arrange
        mock_repo = MagicMock()
        mock_repo.get_by_id = AsyncMock(
            return_value={"registered_device_fingerprint": "mock_hash"}
        )
        mock_repo.update = AsyncMock()
        service = DeviceService(student_repo=mock_repo)

        # We need to mock the hashing to match
        with patch.object(DeviceService, "_hash_device_fingerprint", return_value="mock_hash"):
            # Act
            # Note: verify_student_device raises exception if invalid, returns None if valid
            await service.verify_student_device("student123", "raw_fingerprint")

            # Assert
            mock_repo.get_by_id.assert_called_with("student123")

    @pytest.mark.asyncio
    async def test_verify_student_device_failure(self):
        """Test failed device verification"""
        # Arrange
        mock_repo = MagicMock()
        mock_repo.get_by_id = AsyncMock(
            return_value={"registered_device_fingerprint": "other_hash"}
        )
        service = DeviceService(student_repo=mock_repo)

        with patch.object(DeviceService, "_hash_device_fingerprint", return_value="mock_hash"):
            # Act & Assert
            with pytest.raises(HTTPException) as exc:
                await service.verify_student_device("student123", "raw_fingerprint")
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
        service = AttendanceService(attendance_repo=mock_repo)

        session = {"session_id": "session123", "name": "Test Session"}
        trust_result = {"score": 80, "status": "ACCEPT", "breakdown": {}, "flags": []}

        # Act
        record = await service.record_attendance("student123", session, trust_result)

        # Assert
        assert record["id"] == "record123"
        assert record["status"] == "present"
        mock_repo.create_attendance_record.assert_called()
