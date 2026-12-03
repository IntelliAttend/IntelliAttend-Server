"""
AttendanceSummaryService — Batch recomputation of attendance_summary after session end.

The attendance_summary table stores per-student, per-course attendance percentages.
It is recomputed when a session ends (called from SessionService.end_session).
"""

import logging
from datetime import UTC, datetime

from sqlalchemy import func, select

from app.core.constants import SessionStatus
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.attendance_session import AttendanceRecord, AttendanceSession, AttendanceSummary
from app.models.enrollment import Enrollment

logger = logging.getLogger(__name__)


class AttendanceSummaryService:
    """Recompute attendance_summary for all students affected by a session."""

    @staticmethod
    async def recompute_for_session(session_id: str) -> int:
        """Recompute attendance_summary for all students enrolled in the session's course+section.

        Scoped to the current academic_year + semester (from the session record).
        Only counts sessions within the same semester to avoid diluting percentages
        across years.

        Returns the number of summary rows updated.
        """
        from app.repositories.session_repository import SessionRepository

        session = await SessionRepository().get_by_id(session_id)
        if not session:
            logger.warning("recompute_for_session: session %s not found", session_id)
            return 0

        course_code = session.course_code
        section_id = session.section_id
        academic_year = getattr(session, "academic_year", None)
        semester = getattr(session, "semester", None)

        if not course_code or not section_id:
            logger.warning("recompute_for_session: session %s missing course/section", session_id)
            return 0

        # Fallback: resolve from enrollment if session doesn't have academic_year/semester
        if not academic_year or not semester:
            factory = get_session_factory()
            async with factory() as db:
                enrollment_result = await db.execute(
                    scope_select(select(Enrollment), Enrollment)
                    .where(
                        Enrollment.section_id == section_id,
                        Enrollment.course_code == course_code,
                        Enrollment.status == "active",
                    )
                    .limit(1)
                )
                sample_enrollment = enrollment_result.scalar_one_or_none()
                if sample_enrollment:
                    academic_year = sample_enrollment.academic_year
                    semester = sample_enrollment.semester

            if not academic_year or not semester:
                logger.warning(
                    "recompute_for_session: session %s missing academic_year/semester",
                    session_id,
                )
                return 0

        factory = get_session_factory()
        updated_count = 0

        async with factory() as db:
            # 1. Get all active enrollments for this course+section in this semester
            enrollments_result = await db.execute(
                scope_select(select(Enrollment.student_id), Enrollment).where(
                    Enrollment.section_id == section_id,
                    Enrollment.course_code == course_code,
                    Enrollment.academic_year == academic_year,
                    Enrollment.semester == semester,
                    Enrollment.status == "active",
                )
            )
            student_ids = [row[0] for row in enrollments_result.all()]

            if not student_ids:
                return 0

            # 2. Get all session IDs for this course+section in this semester
            #    NOTE: statuses are stored UPPERCASE (SessionStatus.CLOSED)
            sessions_result = await db.execute(
                scope_select(select(AttendanceSession.id), AttendanceSession).where(
                    AttendanceSession.course_code == course_code,
                    AttendanceSession.section_id == section_id,
                    AttendanceSession.academic_year == academic_year,
                    AttendanceSession.semester == semester,
                    AttendanceSession.status == SessionStatus.CLOSED,
                )
            )
            all_session_ids = [row[0] for row in sessions_result.all()]
            total_sessions = len(all_session_ids)

            if total_sessions == 0:
                return 0

            # 3. For each student, count attended sessions and upsert summary
            for student_id in student_ids:
                attended_result = await db.execute(
                    select(func.count(AttendanceRecord.id)).where(
                        AttendanceRecord.student_id == student_id,
                        AttendanceRecord.session_id.in_(all_session_ids),
                        AttendanceRecord.status == "present",
                    )
                )
                attended_sessions = attended_result.scalar() or 0
                attendance_percentage = (
                    round((attended_sessions / total_sessions) * 100, 1)
                    if total_sessions > 0
                    else 0.0
                )

                # Upsert attendance_summary
                existing_result = await db.execute(
                    scope_select(select(AttendanceSummary), AttendanceSummary).where(
                        AttendanceSummary.student_id == student_id,
                        AttendanceSummary.course_code == course_code,
                        AttendanceSummary.section_id == section_id,
                        AttendanceSummary.academic_year == academic_year,
                        AttendanceSummary.semester == semester,
                    )
                )
                existing = existing_result.scalar_one_or_none()

                now = datetime.now(UTC)

                if existing:
                    existing.total_sessions = total_sessions
                    existing.attended_sessions = attended_sessions
                    existing.attendance_percentage = attendance_percentage
                    existing.updated_at = now
                else:
                    summary = AttendanceSummary(
                        student_id=student_id,
                        course_code=course_code,
                        section_id=section_id,
                        total_sessions=total_sessions,
                        attended_sessions=attended_sessions,
                        attendance_percentage=attendance_percentage,
                        academic_year=academic_year,
                        semester=semester,
                        updated_at=now,
                    )
                    db.add(summary)

                updated_count += 1

            await db.commit()

        logger.info(
            "recompute_for_session: session=%s course=%s section=%s year=%s sem=%s updated=%d students",
            session_id,
            course_code,
            section_id,
            academic_year,
            semester,
            updated_count,
        )
        return updated_count
