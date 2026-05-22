"""
Session Repository - Handles all session-related database operations

COLLECTION ARCHITECTURE (Split-Brain Resolution):
  - ActiveSessions: SOURCE OF TRUTH for all live session reads and writes.
                    Every query checking "is this class active right now?"
                    MUST go through ActiveSessionRepository.
  - sessions:       ARCHIVAL COLLECTION only. Written to when a session ends.
                    Historical reads ("show me last week's attendance") go here.
                    NEVER query sessions for live-class logic.

Live Read  → ActiveSessionRepository
History    → SessionRepository
Archival   → SessionRepository.archive_session()
"""

import logging
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class SessionRepository(BaseRepository):
    """Repository for HISTORICAL session data (archival only).

    WARNING: Do NOT use for live-class queries. Those go to ActiveSessionRepository.
    """

    collection_name = "sessions"

    async def get_active_session_by_faculty(self, faculty_id: str) -> dict[str, Any] | None:
        """
        DEPRECATED: Live reads must use ActiveSessionRepository.
        Queries the historical sessions collection — will NOT find sessions
        created via the v2 preflight/ignition flow (which live in ActiveSessions).
        """
        logger.warning(
            "DEPRECATED: SessionRepository.get_active_session_by_faculty(%s) queries 'sessions' "
            "collection. Use ActiveSessionRepository for live reads.", faculty_id
        )
        return await self.find_one({"faculty_id": faculty_id, "status": "active"})

    async def get_sessions_by_class(
        self, class_id: str, limit: int | None = 50
    ) -> list[dict[str, Any]]:
        """
        Get historical sessions for a class (archival reads only).
        """
        return await self.find_many(
            filters={"class_id": class_id}, limit=limit, order_by="created_at", descending=True
        )

    async def archive_session(self, session_id: str, data: dict[str, Any]) -> None:
        """
        Archive final session state to the permanent sessions collection.
        Uses set(merge=True) so it creates the document if it doesn't exist
        (safe for v2 sessions that were never written to this collection before).

        Args:
            session_id: Session identifier
            data: Final session state to persist
        """
        doc_ref = self.db.collection(self.collection_name).document(session_id)
        await doc_ref.set(data, merge=True)

    async def get_total_present_count(self, session_id: str) -> int:
        """
        Get total number of students present by aggregating distributed shards.
        ARCHIVAL READ — counts are persisted to shards under the sessions collection.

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
    """Repository for LIVE session reads/writes (ActiveSessions collection).

    This is the single source of truth for all "is this class active right now?"
    queries.  Every hot-path method in SessionService that checks session state
    MUST use this repository.
    """

    collection_name = "sessions"

    async def get_live_session(self, session_id: str) -> dict[str, Any] | None:
        """Get a live session by ID from ActiveSessions collection.

        This is the canonical live-read method. Returns None if the session
        doesn't exist or has been archived (status = ended/completed/expired).
        """
        return await self.get_by_id(session_id)

    async def get_active_sessions(self) -> list[str]:
        """
        Get all currently active session IDs from ActiveSessions.
        Queries for status == "active" only (excludes pre-allocated, ended, etc.)
        """
        sessions = await self.find_many(filters={"status": "active"})
        return [s["id"] for s in sessions]

    async def expire_session(self, session_id: str, terminal_status: str = "expired") -> None:
        """
        Mark active session as expired/ended in the ActiveSessions collection.

        Args:
            session_id: Session identifier
            terminal_status: One of "ended", "expired", "completed"
        """
        from app.core.firebase import SERVER_TIMESTAMP

        await self.update(session_id, {"status": terminal_status, "endedAt": SERVER_TIMESTAMP})
