"""
Unit tests for RBAC (Role-Based Access Control)
"""

import pytest
from fastapi import HTTPException

from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile


class TestRBAC:
    """Test role-based access control"""

    @pytest.mark.asyncio
    async def test_role_checker_admin_access_granted(self):
        """Test admin user can access admin-only endpoint"""
        # Arrange
        admin_user = UserProfile(
            id="user123",
            user_id="user123",
            name="Admin User",
            email="admin@example.com",
            role="admin",
        )
        check_role = role_checker(["admin"])

        # Act
        result = await check_role(current_user=admin_user)

        # Assert
        assert result.role == "admin"

    @pytest.mark.asyncio
    async def test_role_checker_faculty_access_granted(self):
        """Test faculty user can access faculty endpoints"""
        # Arrange
        faculty_user = UserProfile(
            id="faculty123",
            user_id="faculty123",
            name="Faculty User",
            email="faculty@example.com",
            role="faculty",
        )
        check_role = role_checker(["faculty", "admin"])

        # Act
        result = await check_role(current_user=faculty_user)

        # Assert
        assert result.role == "faculty"

    @pytest.mark.asyncio
    async def test_role_checker_student_denied_admin(self):
        """Test student cannot access admin-only endpoint"""
        # Arrange
        student_user = UserProfile(
            id="student123",
            user_id="student123",
            name="Student User",
            email="student@example.com",
            role="student",
        )
        check_role = role_checker(["admin"])

        # Act & Assert
        with pytest.raises(HTTPException) as exc_info:
            await check_role(current_user=student_user)

        assert exc_info.value.status_code == 403
        assert "INSUFFICIENT_PERMISSIONS" in str(exc_info.value.detail)

    @pytest.mark.asyncio
    async def test_role_checker_student_denied_faculty(self):
        """Test student cannot access faculty-only endpoint"""
        # Arrange
        student_user = UserProfile(
            id="student123",
            user_id="student123",
            name="Student User",
            email="student@example.com",
            role="student",
        )
        check_role = role_checker(["faculty", "admin"])

        # Act & Assert
        with pytest.raises(HTTPException) as exc_info:
            await check_role(current_user=student_user)

        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_role_checker_multiple_roles(self):
        """Test endpoint allowing multiple roles"""
        # Arrange
        check_role = role_checker(["student", "faculty", "admin"])

        for role in ["student", "faculty", "admin"]:
            user = UserProfile(
                id=f"{role}123",
                user_id=f"{role}123",
                name=f"{role.title()} User",
                email=f"{role}@example.com",
                role=role,
            )

            # Act
            result = await check_role(current_user=user)

            # Assert
            assert result.role == role
