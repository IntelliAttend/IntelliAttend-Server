import logging
from datetime import UTC, datetime, timezone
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
        topics = await FacultyHydrationService._get_topics(cohorts)
        attendance_stats = await FacultyHydrationService._get_attendance_stats(rosters)

        schedule_list = FacultyHydrationService._build_schedule_flat_list(schedule)

        payload: dict[str, Any] = {
            "profile": profile,
            "faculty_profile": profile,
            "cohorts": cohorts,
            "schedule": schedule,
            "schedule_list": schedule_list,
            "rosters": rosters,
            "topics": topics,
            "attendance_stats": attendance_stats,
            "adhoc_sessions": [],
            "current_server_time": datetime.now(UTC).isoformat(),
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
                    User.email,
                    User.phone,
                    StudentProfile.roll_number,
                    StudentProfile.gender,
                    StudentProfile.department_id,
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
                        "email": row.email,
                        "phone": row.phone,
                        "gender": row.gender,
                        "department_id": row.department_id,
                    }
                )

            for key in cohort_keys:
                rosters.setdefault(key, [])

        return rosters

    @staticmethod
    async def _get_topics(cohorts: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        if not cohorts:
            return {}

        from app.models.syllabus import SyllabusUnit, TopicCompletion

        topics_map: dict[str, list[dict[str, Any]]] = {}
        async with get_session()() as session:
            course_codes = list({c["course_code"] for c in cohorts})
            if not course_codes:
                return {}

            units_stmt = select(SyllabusUnit).where(
                SyllabusUnit.course_code.in_(course_codes)
            )
            units_res = await session.execute(units_stmt)
            units = units_res.scalars().all()

            unit_map: dict[str, list[dict[str, Any]]] = {}
            for u in units:
                key = u.course_code
                if key not in unit_map:
                    unit_map[key] = []
                unit_map[key].append({
                    "unit_id": u.id,
                    "unit_number": u.unit_number,
                    "title": u.title,
                    "topics": u.topics or [],
                })

            section_course_pairs = [(c["section_id"], c["course_code"]) for c in cohorts]
            if section_course_pairs:
                comp_stmt = select(TopicCompletion).where(
                    TopicCompletion.is_completed.is_(True)
                )
                from sqlalchemy import tuple_
                comp_stmt = comp_stmt.where(
                    tuple_(TopicCompletion.section_id, TopicCompletion.course_code).in_(
                        section_course_pairs
                    )
                )
                comp_res = await session.execute(comp_stmt)
                completions = comp_res.scalars().all()

                completed_set: dict[str, set[int]] = {}
                for c in completions:
                    pair_key = f"{c.section_id}_{c.course_code}"
                    if pair_key not in completed_set:
                        completed_set[pair_key] = set()
                    completed_set[pair_key].add(c.topic_index)

            for cohort in cohorts:
                section_id = cohort["section_id"]
                course_code = cohort["course_code"]
                roster_key = f"{section_id}_{course_code}"

                course_units = unit_map.get(course_code, [])
                completed_indices = completed_set.get(roster_key, set())

                cohort_topics = []
                for unit in course_units:
                    for idx, topic_name in enumerate(unit["topics"]):
                        is_completed = idx in completed_indices
                        cohort_topics.append({
                            "name": topic_name,
                            "unit_number": unit["unit_number"],
                            "unit_title": unit["title"],
                            "is_completed": is_completed,
                        })

                topics_map[roster_key] = cohort_topics

        return topics_map

    @staticmethod
    async def _get_attendance_stats(rosters: dict[str, list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
        if not rosters:
            return {}

        from sqlalchemy import func, tuple_

        from app.models.attendance_session import AttendanceRecord, AttendanceSession

        stats_map: dict[str, dict[str, Any]] = {}
        async with get_session()() as session:
            for roster_key, students in rosters.items():
                if not students:
                    continue

                parts = roster_key.split("_", 1)
                if len(parts) != 2:
                    continue
                section_id, course_code = parts

                student_ids = [s["student_id"] for s in students]

                stmt = (
                    select(
                        AttendanceRecord.student_id,
                        func.count(AttendanceRecord.id).label("total_sessions"),
                        func.sum(
                            func.cast(AttendanceRecord.status == "present", type_=func.count().type)
                        ).label("attended_sessions"),
                    )
                    .join(
                        AttendanceSession,
                        AttendanceRecord.session_id == AttendanceSession.id,
                    )
                    .where(
                        AttendanceSession.section_id == section_id,
                        AttendanceSession.course_code == course_code,
                        AttendanceRecord.student_id.in_(student_ids),
                    )
                    .group_by(AttendanceRecord.student_id)
                )
                result = await session.execute(stmt)
                rows = result.all()

                student_stats = {}
                for row in rows:
                    total = row.total_sessions or 0
                    attended = row.attended_sessions or 0
                    pct = (attended / total * 100) if total > 0 else 0.0
                    student_stats[row.student_id] = {
                        "total_sessions": total,
                        "attended_sessions": attended,
                        "attendance_pct": round(pct, 2),
                    }

                for student in students:
                    sid = student["student_id"]
                    if sid in student_stats:
                        student["attended"] = student_stats[sid]["attended_sessions"]
                        student["total"] = student_stats[sid]["total_sessions"]
                        student["attendance_pct"] = student_stats[sid]["attendance_pct"]

                total_present = sum(
                    1 for s in students if s.get("attendance_pct", 0) >= 75
                )
                total_at_risk = sum(
                    1 for s in students
                    if 0 < s.get("attendance_pct", 0) < 75
                )
                total_students = len(students)

                stats_map[roster_key] = {
                    "total_students": total_students,
                    "present_count": total_present,
                    "at_risk_count": total_at_risk,
                    "absent_count": total_students - total_present - total_at_risk,
                }

        return stats_map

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
