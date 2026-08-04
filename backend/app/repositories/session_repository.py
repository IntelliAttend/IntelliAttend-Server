"""
Session Repository - Handles all session-related database operations
"""

import logging
from datetime import UTC, datetime, timezone
from typing import Any

from app.core.constants import SessionStatus
from app.models.attendance_session import AttendanceSession
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class SessionRepository(BaseRepository):
    """Repository for session data access"""

    model_class = AttendanceSession

    async def get_active_session_by_faculty(self, faculty_id: str) -> AttendanceSession | None:
        return await self.find_one(faculty_id=faculty_id, status=SessionStatus.ACTIVE)

    async def get_session_by_section(
        self, section_id: str, statuses: list[str]
    ) -> AttendanceSession | None:
        """Find a session for a section matching any of the given statuses."""
        from sqlalchemy import select

        async with self.session_factory() as session:
            stmt = (
                select(AttendanceSession)
                .where(
                    AttendanceSession.section_id == section_id,
                    AttendanceSession.status.in_(statuses),
                )
                .order_by(AttendanceSession.created_at.desc())
                .limit(1)
            )
            result = await session.execute(stmt)
            return result.scalar_one_or_none()

    async def get_session_by_room_and_statuses(
        self, room_id: str, statuses: list[str]
    ) -> AttendanceSession | None:
        """Find a session for a room matching any of the given statuses."""
        from sqlalchemy import select

        async with self.session_factory() as session:
            stmt = (
                select(AttendanceSession)
                .where(
                    AttendanceSession.room_id == room_id,
                    AttendanceSession.status.in_(statuses),
                )
                .limit(1)
            )
            result = await session.execute(stmt)
            return result.scalar_one_or_none()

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
        from sqlalchemy import select
        from sqlalchemy import update as sa_update

        async with self.session_factory() as session:
            # Guard: verify current state allows CLOSED transition
            cur = await session.execute(
                select(AttendanceSession.status).where(AttendanceSession.id == session_id)
            )
            current = cur.scalar_one_or_none()
            if current:
                SessionStatus.assert_can_transition(current, SessionStatus.CLOSED)

            stmt = (
                sa_update(AttendanceSession)
                .where(AttendanceSession.id == session_id)
                .values(status=SessionStatus.CLOSED, ended_at=datetime.now(UTC))
            )
            await session.execute(stmt)
            await session.commit()

    async def get_total_present_count(self, session_id: str) -> int:
        from sqlalchemy import func, select

        from app.models.attendance_session import AttendanceRecord

        async with self.session_factory() as session:
            stmt = (
                select(func.count())
                .select_from(AttendanceRecord)
                .where(
                    AttendanceRecord.session_id == session_id,
                )
            )
            result = await session.execute(stmt)
            return result.scalar() or 0

    async def get_roster_count(self, session_id: str) -> int:
        """Get the total number of enrolled students for a session."""
        from sqlalchemy import func, select, text

        async with self.session_factory() as session:
            stmt = (
                select(func.count())
                .select_from(text("enrollments"))
                .where(
                    text(
                        "enrollments.section_id = (SELECT section_id FROM attendance_sessions WHERE id = :sid)"
                    ),
                    text("enrollments.status = 'active'"),
                )
            )
            result = await session.execute(stmt, {"sid": session_id})
            return result.scalar() or 0

    async def find_by_otp_hash(self, otp_hash: str, status: str) -> AttendanceSession | None:
        """Find a session by OTP hash and status. Used as PostgreSQL fallback when Redis is unavailable."""
        from sqlalchemy import select

        async with self.session_factory() as session:
            stmt = (
                select(AttendanceSession)
                .where(
                    AttendanceSession.otp_hash == otp_hash,
                    AttendanceSession.status == status,
                )
                .order_by(AttendanceSession.created_at.desc())
                .limit(1)
            )
            result = await session.execute(stmt)
            return result.scalar_one_or_none()


class ActiveSessionRepository(BaseRepository):
    """Repository for active session token management"""

    model_class = AttendanceSession

    async def get_active_sessions(self) -> list[AttendanceSession]:
        return await self.find_many(
            status=SessionStatus.ACTIVE, order_by="created_at", descending=True
        )

    async def get_live_session(self, session_id: str) -> AttendanceSession | None:
        return await self.get_by_id(session_id)

    async def expire_session(self, session_id: str) -> None:
        await self.update(
            session_id, {"status": SessionStatus.CLOSED, "endedAt": datetime.now(UTC)}
        )
