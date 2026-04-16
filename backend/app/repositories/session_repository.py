"""
Session Repository - Handles all session-related database operations
"""

import logging
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class SessionRepository(BaseRepository):
    """Repository for session data access"""

    collection_name = "sessions"

    async def get_active_session_by_faculty(self, faculty_id: str) -> dict[str, Any] | None:
        """
        Get active session for a faculty member

        Args:
            faculty_id: Faculty identifier

        Returns:
            Active session data or None
        """
        return await self.find_one({"faculty_id": faculty_id, "status": "active"})

    async def get_sessions_by_class(
        self, class_id: str, limit: int | None = 50
    ) -> list[dict[str, Any]]:
        """
        Get sessions for a specific class

        Args:
            class_id: Class/section identifier
            limit: Maximum results

        Returns:
            List of sessions
        """
        return await self.find_many(
            filters={"class_id": class_id}, limit=limit, order_by="created_at", descending=True
        )

    async def end_session(self, session_id: str) -> None:
        """
        Mark session as ended

        Args:
            session_id: Session identifier
        """
        from app.core.firebase import SERVER_TIMESTAMP

        await self.update(session_id, {"status": "ended", "ended_at": SERVER_TIMESTAMP})

    async def get_total_present_count(self, session_id: str) -> int:
        """
        Get total number of students present by aggregating distributed shards.

        Args:
            session_id: Session identifier

        Returns:
            Total count
        """
        shards_ref = (
            self.db.collection(self.collection_name).document(session_id).collection("shards")
        )
        shards = await shards_ref.get()

        total = 0
        for shard in shards:
            total += shard.to_dict().get("count", 0)

        return total


class ActiveSessionRepository(BaseRepository):
    """Repository for active session token management"""

    collection_name = "ActiveSessions"

    async def get_active_sessions(self) -> list[str]:
        """
        Get all active session IDs

        Returns:
            List of active session IDs
        """
        sessions = await self.find_many(filters={"status": "active"})
        return [s["id"] for s in sessions]

    async def expire_session(self, session_id: str) -> None:
        """
        Mark active session as expired

        Args:
            session_id: Session identifier
        """
        from app.core.firebase import SERVER_TIMESTAMP

        await self.update(session_id, {"status": "expired", "endedAt": SERVER_TIMESTAMP})
