from unittest.mock import AsyncMock, patch

# Mock firebase_admin before it's imported by other modules
with (
    patch("firebase_admin.credentials.ApplicationDefault"),
    patch("firebase_admin.initialize_app"),
    patch("firebase_admin.firestore.client"),
):
    import pytest
    from fastapi import HTTPException

    from app.schemas.auth_schema import FirebaseLoginRequest
    from app.services.auth_service import AuthService

    # Mock settings after other imports
    with patch("app.core.config.settings") as mock_settings:
        mock_settings.JWT_SECRET_KEY = "test_secret"
        mock_settings.JWT_ALGORITHM = "HS256"
        mock_settings.JWT_EXPIRES_IN = 3600

    @pytest.mark.asyncio
    @patch("app.services.auth_service.auth.verify_id_token")
    @patch("app.services.auth_service.UserRepository.get_by_id", new_callable=AsyncMock)
    @patch("app.services.auth_service.create_access_token")
    @patch("app.services.auth_service.create_refresh_token")
    async def test_authenticate_with_firebase_success(
        mock_refresh, mock_access, mock_get_user, mock_verify
    ):
        # Setup Mocks
        # primary_id for student with email 'test@mrcet.ac.in' will be 'TEST'
        mock_get_user.return_value = {"id": "TEST", "role": "student"}

        mock_verify.return_value = {
            "uid": "test_uid",
            "phone_number": "+1234567890",
            "email": "test@mrcet.ac.in",
        }

        mock_access.return_value = "access_token"
        mock_refresh.return_value = "refresh_token"

        # Input Data
        login_req = FirebaseLoginRequest(token="valid_token", role="student")

        # Call Service
        response = await AuthService.authenticate_with_firebase(login_req)

        # Assertions
        assert response.access_token == "access_token"
        assert response.refresh_token == "refresh_token"

    @pytest.mark.asyncio
    @patch("app.services.auth_service.auth.verify_id_token")
    async def test_authenticate_with_firebase_invalid_token(mock_verify):
        mock_verify.side_effect = Exception("Invalid token")

        login_req = FirebaseLoginRequest(token="invalid_token", role="student")

        with pytest.raises(HTTPException) as exc:
            await AuthService.authenticate_with_firebase(login_req)

        assert exc.value.status_code == 401
