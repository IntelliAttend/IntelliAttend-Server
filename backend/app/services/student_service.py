"""
Student Service - Aggregates all student-related data
Acts as a unified data source for the mobile app
"""

import asyncio
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.attendance_session import AttendanceSession
from app.models.department import Section
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.services.schedule_service import ScheduleService

logger = logging.getLogger(__name__)


class StudentService:
    @staticmethod
    async def get_full_profile(student_id: str) -> dict[str, Any]:
        """
        Fetches everything about a student in one call:
        - Profile (Normalized & Schema-verified)
        - Section Details
        - Today's Timetable
        """
        email = student_id.strip().lower()

        factory = get_session_factory()

        # 2. Fetch student from PostgreSQL
        async with factory() as session:
            stmt = (
                select(User, StudentProfile)
                .join(StudentProfile, User.id == StudentProfile.user_id)
                .where(User.email == email)
            )
            result = await session.execute(stmt)
            row = result.one_or_none()

            if not row:
                logger.warning("Student %s not found", student_id)
                return {"error": "STUDENT_NOT_FOUND"}

            user, profile = row

        student_data = {
            "id": user.id,
            "email": user.email,
            "name": user.name,
            "roll_number": profile.roll_number,
            "section_id": profile.section_id,
            "department_id": profile.department_id,
            "profile_pic_url": f"https://api.dicebear.com/7.x/identicon/svg?seed={email}",
        }

        section_id = profile.section_id

        # 3. Parallel Enrichment (Section + Timetable)
        schedule = []
        ongoing = None

        if section_id:
            async with factory() as session:
                section_stmt = select(Section).where(Section.id == section_id)
                section_result = await session.execute(section_stmt)
                section_row = section_result.scalar_one_or_none()
                if section_row:
                    student_data["section_details"] = {
                        "id": section_row.id,
                        "name": section_row.name,
                        "academic_year": section_row.academic_year,
                        "semester": section_row.semester,
                    }

                day_name = ScheduleService._get_day_name(datetime.now())
                days_map = {
                    "Monday": 1,
                    "Tuesday": 2,
                    "Wednesday": 3,
                    "Thursday": 4,
                    "Friday": 5,
                    "Saturday": 6,
                    "Sunday": 7,
                }
                day_num = days_map.get(day_name, 0)

                from app.models.enrollment import TimetableSlot

                slots_stmt = (
                    select(TimetableSlot)
                    .where(
                        TimetableSlot.section_id == section_id,
                        TimetableSlot.day_of_week == day_num,
                    )
                    .order_by(TimetableSlot.start_time)
                )
                slots_result = await session.execute(slots_stmt)
                slot_rows = slots_result.scalars().all()

                schedule = []
                for slot in slot_rows:
                    schedule.append(
                        {
                            "slot_id": str(slot.id),
                            "course_code": slot.course_code,
                            "faculty_id": slot.faculty_id,
                            "room_id": slot.room_id or "",
                            "start_time": str(slot.start_time) if slot.start_time else "",
                            "end_time": str(slot.end_time) if slot.end_time else "",
                            "slot_type": slot.slot_type,
                        }
                    )

        student_data["today_schedule"] = schedule

        # 4. State Calculation (Ongoing Class - Live Session Priority)
        current_time_str = datetime.now().strftime("%H:%M")

        # Default from static schedule
        ongoing = next(
            (s for s in schedule if s["start_time"] <= current_time_str <= s["end_time"]), None
        )

        # OVERRIDE: Check for a LIVE session for this section
        if section_id:
            try:
                logger.info("Checking live sessions for section: %s", section_id)
                async with factory() as session:
                    active_stmt = (
                        select(AttendanceSession)
                        .where(
                            AttendanceSession.section_id == section_id,
                            AttendanceSession.status == "ACTIVE",
                        )
                        .order_by(AttendanceSession.created_at.desc())
                        .limit(1)
                    )
                    active_result = await session.execute(active_stmt)
                    active_session = active_result.scalar_one_or_none()

                    if active_session:
                        logger.info("Found active session: %s", active_session.id)
                        ongoing = {
                            "session_id": active_session.id,
                            "subject": active_session.course_code,
                            "room": active_session.room_id,
                            "faculty": active_session.faculty_id,
                            "start_time": str(active_session.started_at)
                            if active_session.started_at
                            else current_time_str,
                            "is_live": True,
                        }
                    else:
                        logger.warning("No active sessions found for section %s", section_id)
            except Exception as e:
                logger.error("Failed to fetch live session for student enrichment: %s", e)

        student_data["ongoing_class"] = ongoing

        return student_data

    @staticmethod
    async def get_by_roll_number(roll_number: str) -> dict[str, Any] | None:
        """Fetch student by roll number (Secondary lookup)."""
        raise NotImplementedError("PostgreSQL migration pending")
