"""
Faculty Repository - Handles faculty-specific database operations
"""

import logging
from datetime import datetime, timezone
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class FacultyRepository(BaseRepository):
    collection_name = "faculty_profiles"

    async def get_faculty_by_email(self, email: str) -> dict[str, Any] | None:
        return await self.find_one({"email": email.strip().lower()})

    async def get_faculty_by_firebase_uid(self, uid: str) -> dict[str, Any] | None:
        return await self.find_one({"firebase_uid": uid})

    async def update_faculty(self, faculty_id: str, updates: dict[str, Any]) -> None:
        updates["updated_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
        await self.update(faculty_id, updates)
