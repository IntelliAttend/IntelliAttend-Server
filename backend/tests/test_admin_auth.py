import sys
from unittest.mock import AsyncMock, MagicMock, patch

# Mock firebase and firestore before ANY app imports
mock_firestore = MagicMock()
sys.modules["google.cloud.firestore"] = mock_firestore
sys.modules["firebase_admin"] = MagicMock()

# Mock the 'db' object that is imported from app.core.firebase
mock_db_obj = MagicMock()
mock_firebase_module = MagicMock()
mock_firebase_module.db = mock_db_obj
sys.modules["app.core.firebase"] = mock_firebase_module

from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from app.schemas.auth_schema import (
    LoginRequest,
)
from app.schemas.super_admin_schema import AdminUserCreate
from app.services.admin_management_service import AdminManagementService
from app.services.auth_service import AuthService


@pytest.fixture
def mock_db():
    # Setup the mock hierarchy to return AsyncMocks for awaited methods
    mock_db_obj.collection.return_value.document.return_value.get = AsyncMock()
    mock_db_obj.collection.return_value.document.return_value.set = AsyncMock()
    mock_db_obj.collection.return_value.document.return_value.update = AsyncMock()
    mock_db_obj.collection.return_value.where.return_value.where.return_value.stream = MagicMock()
    return mock_db_obj


@pytest.mark.asyncio
async def test_create_admin_user(mock_db):
    # Setup
    actor_id = "superadmin1"
    admin_data = AdminUserCreate(
        id="admin1",
        password="password123",
        name="Admin One",
        email="admin1@mrcet.ac.in",
        role="admin",
    )

    mock_doc = MagicMock()
    mock_doc.exists = False
    mock_doc.get = AsyncMock(return_value=mock_doc)
    mock_doc.set = AsyncMock()
    mock_db.collection.return_value.document.return_value = mock_doc

    with patch(
        "app.services.admin_management_service.AuditService.log_action", new_callable=AsyncMock
    ) as mock_audit:
        # Act
        result = await AdminManagementService.create_admin_user(admin_data, actor_id)

        # Assert
        assert result == "admin1"
        mock_doc.set.assert_called_once()
        mock_audit.assert_called_once()


@pytest.mark.asyncio
async def test_admin_login_success(mock_db):
    # Setup
    login_data = LoginRequest(email="admin1@mrcet.ac.in", user_id="admin1", password="password123")

    user_data = {
        "id": "admin1",
        "role": "admin",
        "password_hash": "$2b$12$7kP.yA1j5P7T8m.GvBfE1O/0DqS1HqZJv5Z0E1jR.b1Fk1v1p1W1G",  # "password123" hash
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
            "app.services.auth_service.AuditService.log_action", new_callable=AsyncMock
        ) as mock_audit,
        patch("app.services.auth_service.create_access_token", return_value="access_token"),
        patch("app.services.auth_service.create_refresh_token", return_value="refresh_token"),
    ):

        mock_get_user.return_value = user_data

        # Act
        response = await AuthService.authenticate_user(login_data, "admin")

        # Assert
        assert response.access_token == "access_token"
        mock_audit.assert_called_with(
            actor_id="admin1@mrcet.ac.in",
            action_type="LOGIN_SUCCESS",
            resource="AUTH",
            resource_id="admin1@mrcet.ac.in",
            details={"device": "Unknown", "role": "admin"},
            ip_address="Unknown",
        )


@pytest.mark.asyncio
async def test_admin_login_failure_audit(mock_db):
    # Setup
    login_data = LoginRequest(
        email="admin1@mrcet.ac.in", user_id="admin1", password="wrongpassword"
    )

    user_data = {"id": "admin1", "role": "admin", "password_hash": "some_hash"}

    with (
        patch(
            "app.services.auth_service.UserRepository.get_by_id", new_callable=AsyncMock
        ) as mock_get_user,
        patch(
            "app.services.auth_service.verify_password_async",
            new_callable=AsyncMock,
            return_value=False,
        ),
        patch(
            "app.services.auth_service.AuditService.log_action", new_callable=AsyncMock
        ) as mock_audit,
    ):

        mock_get_user.return_value = user_data

        # Act & Assert
        with pytest.raises(HTTPException):
            await AuthService.authenticate_user(login_data, "admin")

        mock_audit.assert_called_with(
            actor_id="admin1@mrcet.ac.in",
            action_type="LOGIN_FAILED",
            resource="AUTH",
            resource_id="admin1@mrcet.ac.in",
            details={"reason": "Invalid password", "device": "Unknown", "role": "admin"},
            ip_address="Unknown",
        )


@pytest.mark.asyncio
async def test_password_reset_flow(mock_db):
    # 1. Initiate reset
    admin_id = "admin1"
    email = "admin1@mrcet.ac.in"

    mock_user_doc = MagicMock()
    mock_user_doc.exists = True
    mock_user_doc.to_dict.return_value = {"id": admin_id, "email": email}

    mock_db.collection.return_value.document.return_value.get = AsyncMock(
        return_value=mock_user_doc
    )

    token = await AdminManagementService.initiate_password_reset(admin_id, "admin1@mrcet.ac.in")

    assert token is not None

    # 2. Complete reset
    reset_doc = MagicMock()
    reset_doc.exists = True
    reset_doc.to_dict.return_value = {
        "admin_id": admin_id,
        "token": token,
        "expiry": datetime.utcnow() + timedelta(hours=1),
        "used": False,
    }

    mock_db.collection.return_value.document.return_value.get = AsyncMock(return_value=reset_doc)
    mock_db.collection.return_value.document.return_value.update = AsyncMock()

    with patch(
        "app.services.admin_management_service.AuditService.log_action", new_callable=AsyncMock
    ) as mock_audit:
        result = await AdminManagementService.complete_password_reset(token, "newpassword123")
        assert result is True
        mock_audit.assert_called_with(
            actor_id=admin_id,
            action_type="UPDATE",
            resource="USER",
            resource_id=admin_id,
            details={"action": "password_reset", "firebase_uid": None},
        )
