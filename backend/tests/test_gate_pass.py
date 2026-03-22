import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from datetime import datetime, timedelta
from fastapi import HTTPException

# Mock StudentService.db before importing anything that uses it
mock_db = MagicMock()
with patch("app.core.firebase.db", mock_db):
    from app.modules.gatepass.service import GatePassService
    from app.modules.gatepass.schemas import GatePassStatus

@pytest.fixture
def gate_pass_service():
    with patch("app.modules.gatepass.service.GatePassRepository") as mock_gp_repo, \
         patch("app.modules.gatepass.service.BoundaryAuditRepository") as mock_audit_repo, \
         patch("app.modules.gatepass.service.TokenBlacklistRepository") as mock_bl_repo, \
         patch("app.modules.gatepass.service.StudentService") as mock_student_service, \
         patch("app.modules.gatepass.service.NotificationService") as mock_notif_service, \
         patch("app.modules.gatepass.service.websocket_manager") as mock_ws_manager:
        
        service = GatePassService()
        # Re-assign mocks to the service instance
        service.gate_pass_repo = mock_gp_repo.return_value
        service.audit_repo = mock_audit_repo.return_value
        service.blacklist_repo = mock_bl_repo.return_value
        
        # Setup common mock returns
        mock_student_service.get_by_roll_number = AsyncMock()
        mock_student_service.db = MagicMock()
        mock_student_service.db.collection.return_value.document.return_value.update = AsyncMock()
        
        # Async mocks for service calls
        mock_notif_service.send_gate_pass_notification = AsyncMock(return_value=True)
        mock_ws_manager.broadcast = AsyncMock()
        
        yield service, mock_student_service, mock_notif_service, mock_ws_manager

class TestGatePassService:
    @pytest.mark.asyncio
    async def test_issue_gate_pass_success(self, gate_pass_service):
        service, mock_student_service, mock_notif_service, _ = gate_pass_service
        # Arrange
        student_roll = "CS-2024-001"
        student_id = "student_123"
        hod_id = "hod_456"
        
        service.gate_pass_repo.get_active_pass_by_roll_number = AsyncMock(return_value=None)
        service.gate_pass_repo.create = AsyncMock(return_value="pass_id_789")
        
        mock_student_service.get_by_roll_number.return_value = {
            "id": student_id,
            "roll_number": student_roll,
            "name": "Test Student"
        }
        
        # Act
        result = await service.issue_gate_pass(hod_id, student_roll, 30)
        
        # Assert
        assert result["student_id"] == student_id
        assert result["student_roll_number"] == student_roll
        assert result["hod_id"] == hod_id
        assert result["status"] == GatePassStatus.ACTIVE
        assert "token" in result
        service.gate_pass_repo.create.assert_called_once()
        mock_notif_service.send_gate_pass_notification.assert_called_once()

    @pytest.mark.asyncio
    async def test_issue_gate_pass_student_not_found(self, gate_pass_service):
        service, mock_student_service, _, _ = gate_pass_service
        # Arrange
        mock_student_service.get_by_roll_number.return_value = None
        
        # Act & Assert
        with pytest.raises(HTTPException) as exc:
            await service.issue_gate_pass("hod_id", "invalid_roll", 30)
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_verify_and_consume_token_success(self, gate_pass_service):
        service, mock_student_service, _, mock_ws_manager = gate_pass_service
        # Arrange
        token_id = "token_uuid"
        student_id = "student_123"
        roll_number = "CS-2024-001"
        watchman_id = "watchman_999"
        gate_id = "MAIN_GATE"
        
        mock_payload = {
            "sub": student_id,
            "roll_number": roll_number,
            "token_id": token_id,
            "type": "gate_pass",
            "exp": (datetime.utcnow() + timedelta(minutes=30)).timestamp()
        }
        
        with patch("app.modules.gatepass.service.decode_token", return_value=mock_payload):
            service.blacklist_repo.is_blacklisted = AsyncMock(return_value=False)
            service.gate_pass_repo.get_by_token_id = AsyncMock(return_value={
                "id": "pass_doc_id",
                "status": GatePassStatus.ACTIVE,
                "expires_at": datetime.utcnow() + timedelta(minutes=30),
                "token_id": token_id
            })
            service.blacklist_repo.blacklist_token = AsyncMock()
            service.gate_pass_repo.update = AsyncMock()
            service.audit_repo.create = AsyncMock()
            
            # Act
            result = await service.verify_and_consume_token(
                watchman_id, gate_id, "dummy_jwt"
            )
            
            # Assert
            assert result["status"] == "SUCCESS"
            assert result["student_id"] == student_id
            service.blacklist_repo.blacklist_token.assert_called_once()
            service.audit_repo.create.assert_called_once()
            mock_ws_manager.broadcast.assert_called_once()

    @pytest.mark.asyncio
    async def test_verify_and_consume_token_blacklisted(self, gate_pass_service):
        service, _, _, _ = gate_pass_service
        # Arrange
        mock_payload = {
            "sub": "s1", "roll_number": "r1", "token_id": "t1", "type": "gate_pass"
        }
        with patch("app.modules.gatepass.service.decode_token", return_value=mock_payload):
            service.blacklist_repo.is_blacklisted = AsyncMock(return_value=True)
            
            # Act & Assert
            with pytest.raises(HTTPException) as exc:
                await service.verify_and_consume_token("w1", "g1", "jwt")
            assert exc.value.status_code == 403
            assert "ALREADY USED" in exc.value.detail
