"""
Session Repository - Handles all session-related database operations
"""

import logging
from datetime import datetime, timezone
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class SessionRepository(BaseRepository):
    """Repository for session data access"""

    collection_name = "sessions"

    async def get_active_session_by_faculty(self, faculty_id: str) -> dict[str, Any] | None:
        return await self.find_one({"faculty_id": faculty_id, "status": "active"})

    async def get_sessions_by_class(
        self, class_id: str, limit: int | None = 50
    ) -> list[dict[str, Any]]:
        return await self.find_many(
            filters={"class_id": class_id}, limit=limit, order_by="created_at", descending=True
        )

    async def end_session(self, session_id: str) -> None:
        await self.update(session_id, {"status": "ended", "ended_at": datetime.now(timezone.utc)})

    async def get_total_present_count(self, session_id: str) -> int:
        return 0


class ActiveSessionRepository(BaseRepository):
    """Repository for active session token management"""

    collection_name = "ActiveSessions"

    async def get_active_sessions(self) -> list[str]:
        sessions = await self.find_many(filters={"status": "active"})
        return [s["id"] for s in sessions]

    async def expire_session(self, session_id: str) -> None:
        await self.update(session_id, {"status": "expired", "endedAt": datetime.now(timezone.utc)})
