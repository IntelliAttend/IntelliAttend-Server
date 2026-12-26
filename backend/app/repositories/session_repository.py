"""
Session Repository - Handles all session-related database operations
"""

import logging
from datetime import UTC, datetime, timezone
from typing import Any

from app.core.constants import SessionStatus
from app.core.tenancy.repository import scope_select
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
                scope_select(select(AttendanceSession), AttendanceSession)
                .where(
                    AttendanceSession.section_id == section_id,
                    AttendanceSession.status.in_(statuses),
                )
                .order_by(AttendanceSession.created_at.desc())
                .limit(1)
            )
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            return row if isinstance(row, AttendanceSession) else None

    async def get_session_by_room_and_statuses(
        self, room_id: str, statuses: list[str]
    ) -> AttendanceSession | None:
        """Find a session for a room matching any of the given statuses."""
        from sqlalchemy import select

        async with self.session_factory() as session:
            stmt = (
                scope_select(select(AttendanceSession), AttendanceSession)
                .where(
                    AttendanceSession.room_id == room_id,
                    AttendanceSession.status.in_(statuses),
                )
                .limit(1)
            )
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            return row if isinstance(row, AttendanceSession) else None

    async def get_sessions_by_class(
        self, class_id: str, limit: int | None = 50
    ) -> list[AttendanceSession]:
        return await self.find_many(
            filters={"class_id": class_id},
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
                scope_select(select(AttendanceSession.status), AttendanceSession).where(AttendanceSession.id == session_id)
            )
            current = cur.scalar_one_or_none()
            if current:
                SessionStatus.assert_can_transition(current, SessionStatus.CLOSED)

            stmt = (
                sa_update(AttendanceSession)
                .where(AttendanceSession.id == session_id)
                .values(
                    status=SessionStatus.CLOSED,
                    ended_at=datetime.now(UTC),
                )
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

        from app.core.tenancy.context import get_required_tenant

        # A section code and a course code are only unique inside a campus,
        # so the count has to be scoped to the campus as well.
        campus_id = get_required_tenant().tenant_id

        async with self.session_factory() as session:
            stmt = (
                select(func.count())
                .select_from(text("enrollments"))
                .where(
                    text(
                        "enrollments.section_id = (SELECT section_id FROM attendance_sessions "
                        "WHERE id = :sid AND institution_id = :campus)"
                    ),
                    text(
                        "enrollments.course_code = (SELECT course_code FROM attendance_sessions "
                        "WHERE id = :sid AND institution_id = :campus)"
                    ),
                    text("enrollments.status = 'active'"),
                    text("enrollments.institution_id = :campus"),
                )
            )
            result = await session.execute(stmt, {"sid": session_id, "campus": campus_id})
            return result.scalar() or 0

    async def find_by_otp_hash(self, otp_hash: str, status: str) -> AttendanceSession | None:
        """Find a session by OTP hash and status. Used as PostgreSQL fallback when Redis is unavailable."""
        from sqlalchemy import select

        async with self.session_factory() as session:
            stmt = (
                scope_select(select(AttendanceSession), AttendanceSession)
                .where(
                    AttendanceSession.otp_hash == otp_hash,
                    AttendanceSession.status == status,
                )
                .order_by(AttendanceSession.created_at.desc())
                .limit(1)
            )
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            return row if isinstance(row, AttendanceSession) else None

    async def create_or_reopen(self, data: dict[str, Any]) -> AttendanceSession:
        """Create a new session, or reopen a CLOSED/ACTIVE one with the same ID.

        Deterministic session IDs mean re-starting the same slot on the same day
        produces the same ID. If a previous session exists, reset it to PREPARING
        instead of failing with a unique constraint violation.

        When reopening, all stale attendance_records are deleted so the new run
        starts with a clean slate — otherwise old records bleed into the new
        session's report.
        """
        from sqlalchemy import delete as sa_delete
        from sqlalchemy import func, select
        from sqlalchemy import update as sa_update

        from app.models.attendance_session import AttendanceRecord, AttendanceRecordArchive

        session_id = data["id"]
        async with self.session_factory() as db:
            # Try to find existing session
            existing = (
                await db.execute(
                    scope_select(select(AttendanceSession), AttendanceSession).where(AttendanceSession.id == session_id)
                )
            ).scalar_one_or_none()

            if existing:
                # ── Purge-protection for LIVE sessions ────────────────────
                # A re-ignition must NOT wipe committed attendance from a
                # session that is still LIVE (ACTIVE/IGNITING/PREPARING). This
                # happens in shared lab rooms where two boards bind to the same
                # room and derive the SAME deterministic session_id for a
                # scheduled slot; the second board's request_ignition would
                # otherwise purge the records the first board already submitted.
                #
                # A CLOSED session is explicitly NOT protected here — the client
                # supports a legitimate same-slot restart (deterministic IDs mean
                # restarting the same class reuses the id), so ending a class and
                # restarting it must purge old records and start clean.
                if existing.status in (
                    SessionStatus.ACTIVE,
                    SessionStatus.IGNITING,
                    SessionStatus.PREPARING,
                ):
                    record_count = (
                        await db.execute(
                            select(func.count(AttendanceRecord.id)).where(
                                AttendanceRecord.session_id == session_id
                            )
                        )
                    ).scalar_one()
                    if existing.submitted_at is not None or record_count > 0:
                        logger.warning(
                            "Session %s already has attendance (submitted_at=%s, records=%d) "
                            "— re-ignition refused purge to avoid data loss. Returning "
                            "existing %s session.",
                            session_id,
                            existing.submitted_at,
                            record_count,
                            existing.status,
                        )
                        return existing

                if existing.status == SessionStatus.CLOSED:
                    # ATTENDANCE-006: archive displaced marks instead of
                    # deleting them. Deletion orphaned audit rows and made a
                    # same-slot restart unrecoverable.
                    stale = (
                        await db.execute(
                            scope_select(
                                select(AttendanceRecord), AttendanceRecord
                            ).where(AttendanceRecord.session_id == session_id)
                        )
                    ).scalars().all()
                    for mark in stale:
                        db.add(
                            AttendanceRecordArchive(
                                id=mark.id,
                                institution_id=mark.institution_id,
                                session_id=mark.session_id,
                                student_id=mark.student_id,
                                status=mark.status,
                                confidence_score=mark.confidence_score,
                                device_id=mark.device_id,
                                ip_address=mark.ip_address,
                                user_agent=mark.user_agent,
                                scanned_at=mark.scanned_at,
                                created_at=mark.created_at,
                            )
                        )
                    await db.flush()
                    await db.execute(
                        sa_delete(AttendanceRecord).where(AttendanceRecord.session_id == session_id)
                    )
                    now = datetime.now(UTC)
                    await db.execute(
                        sa_update(AttendanceSession)
                        .where(AttendanceSession.id == session_id)
                        .values(
                            status=SessionStatus.PREPARING,
                            version=1,
                            created_at=now,
                            started_at=now,
                            ended_at=None,
                            submitted_at=None,
                            otp_hash=data.get("otp_hash"),
                            faculty_id=data.get("faculty_id", existing.faculty_id),
                            section_id=data.get("section_id", existing.section_id),
                            course_code=data.get("course_code", existing.course_code),
                            room_id=data.get("room_id", existing.room_id),
                            slot_id=data.get("slot_id", existing.slot_id),
                        )
                    )
                    await db.commit()
                    logger.info(
                        "Session %s reopened: purged %s old records, reset to PREPARING",
                        session_id,
                        "stale",
                    )
                    refreshed = (
                        await db.execute(
                            scope_select(select(AttendanceSession), AttendanceSession).where(AttendanceSession.id == session_id)
                        )
                    ).scalar_one_or_none()
                    assert isinstance(refreshed, AttendanceSession)
                    return refreshed
                elif existing.status in (SessionStatus.ACTIVE, SessionStatus.IGNITING):
                    # Session is ACTIVE/IGNITING with no committed attendance —
                    # purge records, reset for new OTP
                    await db.execute(
                        sa_delete(AttendanceRecord).where(AttendanceRecord.session_id == session_id)
                    )
                    now = datetime.now(UTC)
                    await db.execute(
                        sa_update(AttendanceSession)
                        .where(AttendanceSession.id == session_id)
                        .values(
                            status=SessionStatus.PREPARING,
                            version=existing.version + 1,
                            created_at=now,
                            started_at=now,
                            ended_at=None,
                            submitted_at=None,
                            otp_hash=data.get("otp_hash"),
                            faculty_id=data.get("faculty_id", existing.faculty_id),
                            section_id=data.get("section_id", existing.section_id),
                            course_code=data.get("course_code", existing.course_code),
                            room_id=data.get("room_id", existing.room_id),
                            slot_id=data.get("slot_id", existing.slot_id),
                        )
                    )
                    await db.commit()
                    logger.info(
                        "Session %s reset from %s → PREPARING (records purged)",
                        session_id,
                        existing.status,
                    )
                    refreshed = (
                        await db.execute(
                            scope_select(select(AttendanceSession), AttendanceSession).where(AttendanceSession.id == session_id)
                        )
                    ).scalar_one_or_none()
                    assert isinstance(refreshed, AttendanceSession)
                    return refreshed
                else:
                    # Session exists in other state (IDLE, PREPARING, PAUSED) — return as-is
                    logger.info(
                        "Session %s already exists (status=%s) — returning existing",
                        session_id,
                        existing.status,
                    )
                    return existing  # type: ignore[no-any-return]

            # No existing session — create new
            session = AttendanceSession(**data)
            db.add(session)
            await db.commit()
            await db.refresh(session)
            logger.info(
                "SessionManager: created session %s (faculty=%s, section=%s, status=%s)",
                session_id,
                data.get("faculty_id"),
                data.get("section_id"),
                SessionStatus.PREPARING,
            )
            return session


class ActiveSessionRepository(BaseRepository):
    """Repository for active session token management"""

    model_class = AttendanceSession

    async def get_active_sessions(self) -> list[AttendanceSession]:
        return await self.find_many(
            filters={"status": SessionStatus.ACTIVE}, order_by="created_at", descending=True
        )

    async def get_live_session(self, session_id: str) -> AttendanceSession | None:
        return await self.get_by_id(session_id)

    async def expire_session(self, session_id: str) -> None:
        instance = await self.get_by_id(session_id)
        if instance:
            instance.status = SessionStatus.CLOSED
            instance.ended_at = datetime.now(UTC)
            await self.update(instance)
