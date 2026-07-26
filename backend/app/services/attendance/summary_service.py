"""
AttendanceSummaryService — Batch recomputation of attendance_summary after session end.

The attendance_summary table stores per-student, per-course attendance percentages.
It is recomputed when a session ends (called from SessionService.end_session).
"""

import logging
from datetime import UTC, datetime

from sqlalchemy import func, select

from app.core.database import get_session_factory
from app.models.attendance_session import AttendanceRecord, AttendanceSession, AttendanceSummary
from app.models.enrollment import Enrollment

logger = logging.getLogger(__name__)


class AttendanceSummaryService:
    """Recompute attendance_summary for all students affected by a session."""

    @staticmethod
    async def recompute_for_session(session_id: str) -> int:
        """Recompute attendance_summary for all students enrolled in the session's course+section.

        This is called after a session ends. It:
        1. Fetches the session to get course_code, section_id, academic_year, semester
        2. Finds all active enrollments for that course+section
        3. For each student, counts total_sessions and attended_sessions
        4. Upserts attendance_summary rows

        Returns the number of summary rows updated.
        """
        from app.repositories.session_repository import SessionRepository

        session = await SessionRepository().get_by_id(session_id)
        if not session:
            logger.warning("recompute_for_session: session %s not found", session_id)
            return 0

        course_code = session.course_code
        section_id = session.section_id

        if not course_code or not section_id:
            logger.warning("recompute_for_session: session %s missing course/section", session_id)
            return 0

        factory = get_session_factory()
        updated_count = 0

        async with factory() as db:
            # 1. Get academic_year and semester from the session or enrollment
            enrollment_result = await db.execute(
                select(Enrollment).where(
                    Enrollment.section_id == section_id,
                    Enrollment.course_code == course_code,
                    Enrollment.status == "active",
                ).limit(1)
            )
            sample_enrollment = enrollment_result.scalar_one_or_none()
            if not sample_enrollment:
                logger.warning(
                    "recompute_for_session: no enrollments for section=%s course=%s",
                    section_id,
                    course_code,
                )
                return 0

            academic_year = sample_enrollment.academic_year
            semester = sample_enrollment.semester

            # 2. Get all active enrollments for this course+section
            enrollments_result = await db.execute(
                select(Enrollment.student_id).where(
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

            # 3. Get all session IDs for this course+section (same academic year+semester)
            sessions_result = await db.execute(
                select(AttendanceSession.id).where(
                    AttendanceSession.course_code == course_code,
                    AttendanceSession.section_id == section_id,
                    AttendanceSession.status == "closed",
                )
            )
            all_session_ids = [row[0] for row in sessions_result.all()]
            total_sessions = len(all_session_ids)

            if total_sessions == 0:
                return 0

            # 4. For each student, count attended sessions and upsert summary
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
                    select(AttendanceSummary).where(
                        AttendanceSummary.student_id == student_id,
                        AttendanceSummary.course_code == course_code,
                        AttendanceSummary.section_id == section_id,
                        AttendanceSummary.academic_year == academic_year,
                        AttendanceSummary.semester == semester,
                    )
                )
                existing = existing_result.scalar_one_or_none()

                now = datetime.now(UTC).replace(tzinfo=None)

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
            "recompute_for_session: session=%s course=%s section=%s updated=%d students",
            session_id,
            course_code,
            section_id,
            updated_count,
        )
        return updated_count
