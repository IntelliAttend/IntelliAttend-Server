"""
StudentBootstrapService — single orchestration layer for student device hydration.

Aggregates profile, timetable, attendance summary, and feature flags into
a single payload. Uses Redis as a hot cache (300s TTL) to reduce PostgreSQL
load during class-change thundering herds.
"""

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.redis import redis_client
from app.models.attendance_session import AttendanceSummary
from app.models.department import Course, Department, Program, Room, Section
from app.models.enrollment import TimetableSlot
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.services.common.hydration_base import (
    CACHE_PREFIX,
    compute_manifest_hash,
    invalidate_hydration_cache as _invalidate_hydration_cache,
)

logger = logging.getLogger(__name__)

BOOTSTRAP_CACHE_TTL = 300  # 5 minutes
CACHE_ROLE = "student"


class StudentBootstrapService:
    """Orchestrates student hydration data from PostgreSQL + Redis cache."""

    def __init__(self):
        self.session_factory = get_session_factory()

    async def get_hydration_data(
        self, user_id: str, section_id: str | None
    ) -> dict:
        """Return the consolidated hydration payload with manifest hash.

        Cache hierarchy:
            1. Redis key ``hydrate:student:{user_id}`` (fast hit, 300s TTL)
            2. PostgreSQL queries (cache miss / first load)
        """
        cache_key = f"{CACHE_ROLE}:{user_id}"
        full_key = f"{CACHE_PREFIX}{cache_key}"
        # ── 1. Redis fast path ────────────────────────────────────────────
        if redis_client:
            try:
                cached = await redis_client.get(full_key)
                if cached:
                    logger.debug("Bootstrap cache HIT for user=%s", user_id)
                    return json.loads(cached)
            except Exception:
                logger.debug("Bootstrap cache read error", exc_info=True)

        # ── 2. PostgreSQL queries ─────────────────────────────────────────
        logger.debug("Bootstrap cache MISS for user=%s — querying PostgreSQL", user_id)

        profile = await self._get_profile(user_id)
        timetable = await self._get_timetable(section_id) if section_id else []
        attendance = await self._get_attendance_summary(user_id)

        payload: dict = {
            "personal_metrics": profile,
            "timetable_slots": timetable,
            "attendance_summary": attendance,
            "current_server_time": datetime.now(timezone.utc).isoformat(),
            "timezone": "Asia/Kolkata",
        }

        payload["manifest_hash"] = compute_manifest_hash(payload)

        # ── 3. Write to Redis cache ───────────────────────────────────────
        if redis_client:
            try:
                await redis_client.setex(full_key, BOOTSTRAP_CACHE_TTL, json.dumps(payload, default=str))
            except Exception:
                logger.debug("Bootstrap cache write error", exc_info=True)

        return payload

    # ── Profile ───────────────────────────────────────────────────────────

    async def _get_profile(self, user_id: str) -> dict:
        """Build the personal_metrics block."""
        async with self.session_factory() as session:
            user = await session.get(User, user_id)
            if not user:
                return {}

            sp = None
            if user.role == "student":
                stmt = select(StudentProfile).where(StudentProfile.user_id == user_id)
                result = await session.execute(stmt)
                sp = result.scalar_one_or_none()

            # Resolve department name
            department_name = None
            if sp and sp.department_id:
                dept = await session.get(Department, sp.department_id)
                department_name = dept.name if dept else None

            # Build profile dict
            profile = {
                "user_id": user.id,
                "name": user.name,
                "email": user.email,
                "role": user.role,
                "department": department_name,
                "roll_number": sp.roll_number if sp else None,
                "section_id": sp.section_id if sp else None,
            }

            # Enrich with section + department names
            if sp and sp.section_id:
                section = await session.get(Section, sp.section_id)
                if section:
                    profile["section_name"] = section.name
                    profile["academic_year"] = section.academic_year
                    profile["semester"] = section.semester

            # Attendance stats from pre-computed summary
            summary_stmt = (
                select(AttendanceSummary)
                .where(AttendanceSummary.student_id == user_id)
            )
            summary_result = await session.execute(summary_stmt)
            summaries = list(summary_result.scalars().all())
            if summaries:
                total = sum(s.total_sessions for s in summaries)
                attended = sum(s.attended_sessions for s in summaries)
                profile["total_classes"] = total
                profile["attended_classes"] = attended
                profile["attendance_percentage"] = round(
                    (attended / total * 100) if total > 0 else 0.0, 2
                )
            else:
                profile["total_classes"] = 0
                profile["attended_classes"] = 0
                profile["attendance_percentage"] = 0.0

            return profile

    # ── Timetable ─────────────────────────────────────────────────────────

    async def _get_timetable(self, section_id: str) -> list[dict]:
        """Build the timetable_slots block."""
        DAY_NAMES_MAP = {
            1: "Monday", 2: "Tuesday", 3: "Wednesday",
            4: "Thursday", 5: "Friday", 6: "Saturday", 7: "Sunday",
        }
        async with self.session_factory() as session:
            stmt = (
                select(TimetableSlot)
                .where(TimetableSlot.section_id == section_id)
            )
            result = await session.execute(stmt)
            slots = list(result.scalars().all())

            timetable = []
            for slot in slots:
                # Resolve course name
                course_name = slot.course_code
                if slot.course_code:
                    course = await session.get(Course, slot.course_code)
                    if course:
                        course_name = course.name or course.code

                # Resolve room number
                room_number = slot.room_id or ""
                if slot.room_id:
                    room = await session.get(Room, slot.room_id)
                    if room:
                        room_number = room.room_number or room.id

                timetable.append({
                    "slot_id": str(slot.id),
                    "id": str(slot.id),
                    "course_code": slot.course_code,
                    "course_name": course_name,
                    "subject_name": course_name,
                    "subject_code": slot.course_code,
                    "section_id": slot.section_id,
                    "faculty_id": slot.faculty_id,
                    "faculty_emails": [slot.faculty_id] if slot.faculty_id else [],
                    "room_number": room_number,
                    "day_of_week": DAY_NAMES_MAP.get(slot.day_of_week, "Monday"),
                    "start_time": str(slot.start_time) if slot.start_time else "",
                    "end_time": str(slot.end_time) if slot.end_time else "",
                    "slot_type": slot.slot_type,
                    "class_type": "Lecture",
                })

            return timetable

    # ── Attendance Summary ────────────────────────────────────────────────

    async def _get_attendance_summary(self, user_id: str) -> list[dict]:
        """Build the attendance_summary block from the pre-computed table."""
        async with self.session_factory() as session:
            stmt = (
                select(AttendanceSummary)
                .where(AttendanceSummary.student_id == user_id)
            )
            result = await session.execute(stmt)
            summaries = list(result.scalars().all())

            return [
                {
                    "course_code": s.course_code,
                    "section_id": s.section_id,
                    "total_sessions": s.total_sessions,
                    "attended_sessions": s.attended_sessions,
                    "attendance_percentage": float(s.attendance_percentage),
                    "academic_year": s.academic_year,
                    "semester": s.semester,
                }
                for s in summaries
            ]


    async def invalidate_cache(self, user_id: str) -> None:
        """Force cache invalidation (call after profile update)."""
        await _invalidate_hydration_cache(CACHE_ROLE, user_id)
