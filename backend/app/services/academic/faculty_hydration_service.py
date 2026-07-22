import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.orm import joinedload

from app.models.department import Course, Department, Room, Section
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.faculty_profile import FacultyProfile
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.services.common.hydration_base import (
    compute_manifest_hash,
    get_cached,
    get_session,
    invalidate_hydration_cache,
    set_cache,
)

logger = logging.getLogger(__name__)

DAY_NAMES = {
    1: "monday",
    2: "tuesday",
    3: "wednesday",
    4: "thursday",
    5: "friday",
    6: "saturday",
    7: "sunday",
}

CACHE_ROLE = "faculty"


class FacultyHydrationService:
    @staticmethod
    async def get_hydration_data(faculty_id: str) -> dict[str, Any]:
        cached = await get_cached(f"{CACHE_ROLE}:{faculty_id}")
        if cached:
            return cached

        profile = await FacultyHydrationService._get_profile(faculty_id)
        cohorts = await FacultyHydrationService._get_cohorts(faculty_id)
        schedule = await FacultyHydrationService._get_schedule(faculty_id)
        rosters = await FacultyHydrationService._get_rosters(cohorts)

        schedule_list = FacultyHydrationService._build_schedule_flat_list(schedule)

        payload: dict[str, Any] = {
            "profile": profile,
            "faculty_profile": profile,
            "cohorts": cohorts,
            "schedule": schedule,
            "schedule_list": schedule_list,
            "rosters": rosters,
            "adhoc_sessions": [],
            "current_server_time": datetime.now(timezone.utc).isoformat(),
            "timezone": "Asia/Kolkata",
        }

        payload["manifest_hash"] = compute_manifest_hash(payload)
        payload["manifest_version"] = 1

        await set_cache(f"{CACHE_ROLE}:{faculty_id}", payload)

        return payload

    @staticmethod
    async def _get_profile(faculty_id: str) -> dict[str, Any]:
        async with get_session()() as session:
            stmt = (
                select(User, FacultyProfile, Department)
                .outerjoin(FacultyProfile, User.id == FacultyProfile.user_id)
                .outerjoin(Department, FacultyProfile.department_id == Department.id)
                .where(User.id == faculty_id)
            )
            result = await session.execute(stmt)
            row = result.one_or_none()
            if not row:
                return {}

            user, fp, dept = row
            return {
                "user_id": user.id,
                "name": user.name or faculty_id.split("@")[0],
                "email": user.email,
                "role": user.role,
                "department": dept.name if dept else None,
                "department_id": fp.department_id if fp else None,
                "designation": fp.designation if fp else None,
                "employee_id": fp.employee_id if fp else None,
                "is_registered": user.auth_status == "active",
                "faculty_id": user.id,
            }

    @staticmethod
    async def _get_cohorts(faculty_id: str) -> list[dict[str, Any]]:
        async with get_session()() as session:
            stmt = (
                select(
                    TimetableSlot.section_id,
                    TimetableSlot.course_code,
                    Section.name.label("section_name"),
                    Section.academic_year,
                    Section.semester,
                    Course.name.label("course_name"),
                    Course.short_name,
                    Course.regulation_code,
                )
                .join(Section, TimetableSlot.section_id == Section.id)
                .join(Course, TimetableSlot.course_code == Course.code)
                .where(TimetableSlot.faculty_id == faculty_id)
                .distinct()
            )
            result = await session.execute(stmt)
            rows = result.all()

            cohorts = []
            seen = set()
            for row in rows:
                key = (row.section_id, row.course_code)
                if key in seen:
                    continue
                seen.add(key)
                cohorts.append(
                    {
                        "section_id": row.section_id,
                        "section_name": row.section_name,
                        "course_code": row.course_code,
                        "course_name": row.course_name,
                        "short_name": row.short_name or "NA",
                        "regulation_code": row.regulation_code,
                        "academic_year": row.academic_year,
                        "semester": row.semester,
                    }
                )
            return cohorts

    @staticmethod
    async def _get_schedule(faculty_id: str) -> dict[str, list[dict[str, Any]]]:
        async with get_session()() as session:
            stmt = (
                select(
                    TimetableSlot,
                    Course.name.label("course_name"),
                    Section.name.label("section_name"),
                    Room.room_number,
                )
                .join(Course, TimetableSlot.course_code == Course.code)
                .join(Section, TimetableSlot.section_id == Section.id)
                .outerjoin(Room, TimetableSlot.room_id == Room.id)
                .where(TimetableSlot.faculty_id == faculty_id)
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            result = await session.execute(stmt)
            rows = result.all()

            schedule: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                slot = row[0]
                day_name = DAY_NAMES.get(slot.day_of_week, "unknown")

                slot_data = {
                    "slot_id": str(slot.id),
                    "course_code": slot.course_code,
                    "course_name": row.course_name,
                    "section_id": slot.section_id,
                    "section_name": row.section_name,
                    "room_number": row.room_number or slot.room_id or "",
                    "room_id": slot.room_id,
                    "start_time": str(slot.start_time) if slot.start_time else "",
                    "end_time": str(slot.end_time) if slot.end_time else "",
                    "slot_type": slot.slot_type,
                }

                if day_name not in schedule:
                    schedule[day_name] = []
                schedule[day_name].append(slot_data)

            return schedule

    @staticmethod
    async def _get_rosters(cohorts: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        if not cohorts:
            return {}

        rosters: dict[str, list[dict[str, Any]]] = {}
        async with get_session()() as session:
            pairs = [(c["section_id"], c["course_code"]) for c in cohorts]
            cohort_keys = [f"{s}_{c}" for s, c in pairs]

            stmt = (
                select(
                    User.id.label("student_id"),
                    User.name,
                    StudentProfile.roll_number,
                    Enrollment.section_id,
                    Enrollment.course_code,
                )
                .join(Enrollment, User.id == Enrollment.student_id)
                .outerjoin(StudentProfile, User.id == StudentProfile.user_id)
                .where(
                    Enrollment.status == "active",
                    tuple_(Enrollment.section_id, Enrollment.course_code).in_(pairs),
                )
            )
            result = await session.execute(stmt)

            for row in result.all():
                key = f"{row.section_id}_{row.course_code}"
                if key not in rosters:
                    rosters[key] = []
                rosters[key].append(
                    {
                        "student_id": row.student_id,
                        "name": row.name,
                        "roll_number": row.roll_number,
                    }
                )

            for key in cohort_keys:
                rosters.setdefault(key, [])

        return rosters

    @staticmethod
    def _build_schedule_flat_list(
        schedule: dict[str, list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        day_to_int = {
            "monday": 1,
            "tuesday": 2,
            "wednesday": 3,
            "thursday": 4,
            "friday": 5,
            "saturday": 6,
            "sunday": 7,
        }
        flat: list[dict[str, Any]] = []
        for day_name, slots in schedule.items():
            day_int = day_to_int.get(day_name.lower(), 0)
            for slot in slots:
                slot_copy = dict(slot)
                slot_copy["id"] = slot_copy.get("slot_id", "")
                slot_copy["subject_name"] = slot_copy.get(
                    "course_name", slot_copy.get("course_code", "")
                )
                slot_copy["subject_code"] = slot_copy.get("course_code", "")
                slot_copy["day_of_week"] = day_int
                flat.append(slot_copy)
        flat.sort(key=lambda s: (s.get("day_of_week", 0), str(s.get("start_time", ""))))
        return flat

    @staticmethod
    async def invalidate(faculty_id: str):
        await invalidate_hydration_cache(CACHE_ROLE, faculty_id)
