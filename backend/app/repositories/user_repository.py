"""
User Repository - Handles user-related database operations
"""

import logging
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class UserRepository(BaseRepository):
    """Repository for user data access"""

    collection_name = "users"

    async def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        """
        Get user by email address (case-insensitive)

        Args:
            email: User email

        Returns:
            User data or None
        """
        return await self.find_one({"email": email.strip().lower()})

    async def get_user_by_role(self, role: str, email: str) -> dict[str, Any] | None:
        """
        Get user by email and role (case-insensitive email)

        Args:
            role: User role (student, faculty, admin)
            email: User email

        Returns:
            User data or None
        """
        return await self.find_one({"email": email.strip().lower(), "role": role})

    async def get_user_by_roll_number(self, roll_number: str) -> dict[str, Any] | None:
        """
        Get user by roll number (specific to students, case-insensitive)

        Args:
            roll_number: Student roll number

        Returns:
            User data or None
        """
        return await self.find_one({"roll_number": roll_number.strip().lower(), "role": "student"})

    async def create_user(self, user_data: dict[str, Any], user_id: str | None = None) -> str:
        """
        Create new user

        Args:
            user_data: User information
            user_id: Optional user ID (auto-generated if not provided)

        Returns:
            Created user ID
        """
        from app.core.firebase import SERVER_TIMESTAMP

        user_data["created_at"] = SERVER_TIMESTAMP
        return await self.create(user_data, doc_id=user_id)

    async def update_user(self, user_id: str, updates: dict[str, Any]) -> None:
        """
        Update user information

        Args:
            user_id: User identifier
            updates: Fields to update
        """
        from app.core.firebase import SERVER_TIMESTAMP

        updates["updated_at"] = SERVER_TIMESTAMP
        await self.update(user_id, updates)

    async def get_user_by_firebase_uid(self, uid: str) -> dict[str, Any] | None:
        """
        Get user by Firebase UID

        Args:
            uid: Firebase UID

        Returns:
            User data or None
        """
        return await self.find_one({"firebase_uid": uid})


class StudentRepository(BaseRepository):
    """Repository for student-specific data access"""

    collection_name = "students"

    async def get_student_by_roll_number(self, roll_number: str) -> dict[str, Any] | None:
        """
        Get student by roll number (normalized to lowercase)

        Args:
            roll_number: Student roll number

        Returns:
            Student data
        """
        normalized_roll = roll_number.strip().lower()
        return await self.get_by_id(normalized_roll)

    async def get_students_by_class(self, class_id: str) -> list[dict[str, Any]]:
        """
                Get all students in a class
        ...
                Args:
                    class_id: Class/section identifier

                Returns:
                    List of student records
        """
        return await self.find_many(filters={"class_id": class_id})
