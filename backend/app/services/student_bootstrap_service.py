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
from app.models.department import Course, Department, Room, Section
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

    DAY_NAMES = {
        1: "Monday", 2: "Tuesday", 3: "Wednesday",
        4: "Thursday", 5: "Friday", 6: "Saturday", 7: "Sunday",
    }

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
        if redis_client:
            try:
                cached = await redis_client.get(full_key)
                if cached:
                    logger.debug("Bootstrap cache HIT for user=%s", user_id)
                    return json.loads(cached)
            except Exception:
                logger.debug("Bootstrap cache read error", exc_info=True)

        logger.debug("Bootstrap cache MISS for user=%s — querying PostgreSQL", user_id)

        async with self.session_factory() as session:
            profile = await self._get_profile(session, user_id)
            summaries = await self._get_attendance_summary(session, user_id)

            total = sum(s.total_sessions for s in summaries)
            attended = sum(s.attended_sessions for s in summaries)
            profile["total_classes"] = total
            profile["attended_classes"] = attended
            profile["attendance_percentage"] = round(
                (attended / total * 100) if total > 0 else 0.0, 2
            )

            timetable = await self._get_timetable(session, section_id) if section_id else []

        payload: dict = {
            "personal_metrics": profile,
            "timetable_slots": timetable,
            "attendance_summary": [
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
            ],
            "current_server_time": datetime.now(timezone.utc).isoformat(),
            "timezone": "Asia/Kolkata",
        }

        payload["manifest_hash"] = compute_manifest_hash(payload)

        if redis_client:
            try:
                await redis_client.setex(full_key, BOOTSTRAP_CACHE_TTL, json.dumps(payload, default=str))
            except Exception:
                logger.debug("Bootstrap cache write error", exc_info=True)

        return payload

    @staticmethod
    async def _get_profile(session, user_id: str) -> dict:
        stmt = (
            select(User, StudentProfile, Department, Section)
            .outerjoin(StudentProfile, User.id == StudentProfile.user_id)
            .outerjoin(Department, StudentProfile.department_id == Department.id)
            .outerjoin(Section, StudentProfile.section_id == Section.id)
            .where(User.id == user_id)
        )
        result = await session.execute(stmt)
        row = result.one_or_none()
        if not row:
            return {}

        user, sp, dept, section = row
        return {
            "user_id": user.id,
            "name": user.name,
            "email": user.email,
            "role": user.role,
            "department": dept.name if dept else None,
            "roll_number": sp.roll_number if sp else None,
            "section_id": sp.section_id if sp else None,
            "section_name": section.name if section else None,
            "academic_year": section.academic_year if section else None,
            "semester": section.semester if section else None,
            "total_classes": 0,
            "attended_classes": 0,
            "attendance_percentage": 0.0,
        }

    @staticmethod
    async def _get_timetable(session, section_id: str) -> list[dict]:
        stmt = (
            select(TimetableSlot, Course, Room)
            .outerjoin(Course, TimetableSlot.course_code == Course.code)
            .outerjoin(Room, TimetableSlot.room_id == Room.id)
            .where(TimetableSlot.section_id == section_id)
            .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
        )
        result = await session.execute(stmt)
        rows = result.all()

        day_names = StudentBootstrapService.DAY_NAMES
        return [
            {
                "slot_id": str(slot.id),
                "id": str(slot.id),
                "course_code": slot.course_code,
                "course_name": (course.name or course.code) if course else slot.course_code,
                "subject_name": (course.name or course.code) if course else slot.course_code,
                "subject_code": slot.course_code,
                "section_id": slot.section_id,
                "faculty_id": slot.faculty_id,
                "faculty_emails": [slot.faculty_id] if slot.faculty_id else [],
                "room_number": (room.room_number or room.id) if room else (slot.room_id or ""),
                "day_of_week": day_names.get(slot.day_of_week, "Monday"),
                "start_time": str(slot.start_time) if slot.start_time else "",
                "end_time": str(slot.end_time) if slot.end_time else "",
                "slot_type": slot.slot_type,
                "class_type": "Lecture",
            }
            for slot, course, room in rows
        ]

    @staticmethod
    async def _get_attendance_summary(session, user_id: str) -> list:
        stmt = (
            select(AttendanceSummary)
            .where(AttendanceSummary.student_id == user_id)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def invalidate_cache(self, user_id: str) -> None:
        await _invalidate_hydration_cache(CACHE_ROLE, user_id)
