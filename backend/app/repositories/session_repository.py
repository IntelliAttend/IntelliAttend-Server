"""
Session Repository - Handles all session-related database operations
"""

import logging
from datetime import datetime, timezone
from typing import Any

from app.models.attendance import AttendanceSession
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class SessionRepository(BaseRepository):
    """Repository for session data access"""

    model_class = AttendanceSession

    async def get_active_session_by_faculty(self, faculty_id: str) -> AttendanceSession | None:
        return await self.find_one(faculty_id=faculty_id, status="active")

    async def get_sessions_by_class(
        self, class_id: str, limit: int | None = 50
    ) -> list[AttendanceSession]:
        return await self.find_many(
            class_id=class_id,
            limit=limit,
            order_by="created_at",
            descending=True,
        )

    async def end_session(self, session_id: str) -> None:
        from sqlalchemy import update as sa_update

        async with self.session_factory() as session:
            stmt = (
                sa_update(AttendanceSession)
                .where(AttendanceSession.id == session_id)
                .values(status="ended", ended_at=datetime.now(timezone.utc))
            )
            await session.execute(stmt)
            await session.commit()

    async def get_total_present_count(self, session_id: str) -> int:
        from sqlalchemy import func, select

        from app.models.attendance import AttendanceRecord

        async with self.session_factory() as session:
            stmt = select(func.count()).select_from(AttendanceRecord).where(
                AttendanceRecord.session_id == session_id,
            )
            result = await session.execute(stmt)
            return result.scalar() or 0


class ActiveSessionRepository(BaseRepository):
    """Repository for active session token management"""

    model_class = AttendanceSession

    async def get_active_sessions(self) -> list[AttendanceSession]:
        return await self.find_many(status="active", order_by="created_at", descending=True)

    async def get_live_session(self, session_id: str) -> AttendanceSession | None:
        return await self.get_by_id(session_id)

    async def expire_session(self, session_id: str) -> None:
        await self.update(session_id, {"status": "expired", "endedAt": datetime.now(timezone.utc)})
