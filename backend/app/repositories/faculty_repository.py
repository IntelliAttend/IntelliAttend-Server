"""
Faculty Repository - Handles faculty-specific database operations
"""

import logging
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class FacultyRepository(BaseRepository):
    collection_name = "faculty_profiles"

    async def get_faculty_by_email(self, email: str) -> dict[str, Any] | None:
        """
        Get faculty by email address (case-insensitive)

        Args:
            email: Faculty email

        Returns:
            Faculty data or None
        """
        return await self.find_one({"email": email.strip().lower()})

    async def get_faculty_by_firebase_uid(self, uid: str) -> dict[str, Any] | None:
        """
        Get faculty by Firebase UID

        Args:
            uid: Firebase UID

        Returns:
            Faculty data or None
        """
        return await self.find_one({"firebase_uid": uid})

    async def update_faculty(self, faculty_id: str, updates: dict[str, Any]) -> None:
        """
        Update faculty information

        Args:
            faculty_id: Faculty identifier
            updates: Fields to update
        """
        from app.core.firebase import SERVER_TIMESTAMP

        updates["updated_at"] = SERVER_TIMESTAMP
        await self.update(faculty_id, updates)
