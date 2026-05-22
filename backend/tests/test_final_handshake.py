import hashlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, status

from app.core.security import create_access_token, decode_token
from app.schemas.auth_schema import LoginRequest
from app.services.auth_service import AuthService


@pytest.fixture
def mock_request():
    request = MagicMock()
    request.client.host = "127.0.0.1"
    request.headers = {"User-Agent": "Pytest-Device-A", "X-Device-ID": "DEVICE_A_ID"}
    return request


@pytest.mark.asyncio
async def test_student_login_with_hardware_binding(mock_request):
    login_data = LoginRequest(
        email="student_user@mrcet.ac.in",
        user_id="student_user",
        password="password123",
        device_id="DEVICE_A_ID",
    )

    user_data = {
        "id": "STUDENT_USER",
        "roll_number": "STUDENT_USER",
        "email": "student_user@mrcet.ac.in",
        "role": "student",
        "password_hash": "hashed_password",
    }

    with (
        patch(
            "app.services.auth_service.UserRepository.get_by_id", new_callable=AsyncMock
        ) as mock_get_user,
        patch(
            "app.services.auth_service.verify_password_async",
            new_callable=AsyncMock,
            return_value=True,
        ),
        patch(
            "app.services.auth_service.StudentService.get_full_profile", new_callable=AsyncMock
        ) as mock_get_profile,
        patch(
            "app.services.auth_service.AuditService.log_action", new_callable=AsyncMock
        ) as mock_audit,
    ):

        mock_get_user.return_value = user_data
        mock_get_profile.return_value = {"section_id": "SEC1"}

        auth_service = AuthService()
        response = await auth_service.authenticate_user(login_data, "student", mock_request)

        # Verify token contains the hardware hash (dhsh)
        payload = decode_token(response.access_token)
        expected_hash = hashlib.sha256("DEVICE_A_ID".encode()).hexdigest()
        assert payload["dhsh"] == expected_hash
        assert payload["sub"] == "student_user@mrcet.ac.in"


@pytest.mark.asyncio
async def test_faculty_login_with_hardware_binding(mock_request):
    login_data = LoginRequest(
        email="fac03@mrcet.ac.in", user_id="FAC03", password="password123", device_id="FAC_DEVICE_X"
    )

    user_data = {"id": "FAC03", "role": "faculty", "password_hash": "hashed_password"}

    with (
        patch(
            "app.services.auth_service.UserRepository.get_by_id", new_callable=AsyncMock
        ) as mock_get_user,
        patch(
            "app.services.auth_service.verify_password_async",
            new_callable=AsyncMock,
            return_value=True,
        ),
        patch(
            "app.services.auth_service.AuditService.log_action", new_callable=AsyncMock
        ) as mock_audit,
    ):

        mock_get_user.return_value = user_data

        auth_service = AuthService()
        response = await auth_service.authenticate_user(login_data, "faculty", mock_request)

        payload = decode_token(response.access_token)
        expected_hash = hashlib.sha256("FAC_DEVICE_X".encode()).hexdigest()
        assert payload["dhsh"] == expected_hash
        assert response.user["role"] == "faculty"


@pytest.mark.asyncio
async def test_zero_trust_hardware_violation():
    # 1. Login on Device A, get token
    token_data = {
        "sub": "user1",
        "role": "student",
        "dhsh": hashlib.sha256("DEVICE_A_ID".encode()).hexdigest(),
    }
    token = create_access_token(token_data)

    # 2. Try to use that token on Device B
    credentials = MagicMock()
    credentials.credentials = token

    request = MagicMock()
    request.headers = {"X-Device-ID": "DEVICE_B_ID"}  # Different ID!
    request.client.host = "192.168.1.10"
    request.url.path = "/api/v2/attendance/scan"  # Unified scan endpoint

    from app.core.security import get_current_user

    mock_doc = MagicMock()
    mock_doc.id = "user1"
    mock_doc.to_dict.return_value = {"id": "user1", "status": "ACTIVE", "device_id": "DEVICE_A_ID"}

    mock_firebase_user = MagicMock()
    mock_firebase_user.disabled = False

    # Correct path for mocking the Firestore 'db' inside security.py
    with (
        patch("app.core.security.decode_token", return_value=token_data),
        patch(
            "app.services.token_blacklist_service.TokenBlacklistService.is_token_blacklisted",
            return_value=False,
        ),
        patch("app.core.security.db.collection") as mock_coll,
        patch(
            "app.services.audit_service.AuditService.log_action", new_callable=AsyncMock
        ) as mock_audit,
        patch("app.core.security.firebase_auth.get_user", return_value=mock_firebase_user),
        patch("app.core.security.firebase_auth.verify_id_token") as mock_verify,
    ):
        mock_verify.return_value = {"uid": "user1", "email": "user1@test.com", "jti": "test-jti"}

        # Setup mock_coll to return our mock_doc via stream()
        mock_stream = MagicMock()

        async def mock_aiter(self):
            yield mock_doc

        mock_stream.__aiter__ = mock_aiter
        mock_coll.return_value.where.return_value.limit.return_value.stream.return_value = (
            mock_stream
        )

        with pytest.raises(HTTPException) as excinfo:
            await get_current_user(request, credentials)

        assert excinfo.value.status_code == status.HTTP_401_UNAUTHORIZED
        assert "Security violation" in excinfo.value.detail["message"]

        # Ensure it was logged as a security alert
        mock_audit.assert_called_once()
        assert mock_audit.call_args[1]["action_type"] == "HARDWARE_MISMATCH"
