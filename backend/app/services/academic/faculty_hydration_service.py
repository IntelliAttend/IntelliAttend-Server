import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, tuple_

from app.core import time as time_mod
from app.core.tenancy.repository import scope_select
from app.models.department import Course, Department, Room, Section
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.faculty_profile import FacultyProfile
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.services.academic.slot_definition_service import SlotDefinitionService
from app.services.common.hydration_base import (
    compute_manifest_hash,
    get_cached,
    invalidate_hydration_cache,
    session_maker,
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


def _time_to_str(t: Any) -> str:
    """Convert time to HH:MM string."""
    if t is None:
        return ""
    if isinstance(t, str):
        return t
    return t.strftime("%H:%M")  # type: ignore[no-any-return]


def _time_to_minutes(t: Any) -> int:
    """Convert time to minutes since midnight. Handles time objects, strings, and None."""
    if t is None:
        return -1
    if isinstance(t, str):
        # Normalize "10:20:00" to "10:20"
        parts = t.split(":")
        if len(parts) >= 2:
            try:
                return int(parts[0]) * 60 + int(parts[1])
            except (ValueError, IndexError):
                return -1
        return -1
    # Assume time object
    try:
        return t.hour * 60 + t.minute  # type: ignore[no-any-return]
    except AttributeError:
        return -1


class FacultyHydrationService:
    @staticmethod
    async def get_hydration_data(faculty_id: str) -> dict[str, Any]:
        cached = await get_cached(f"{CACHE_ROLE}:{faculty_id}")
        if cached:
            return cached

        profile = await FacultyHydrationService._get_profile(faculty_id)
        cohorts = await FacultyHydrationService._get_cohorts(faculty_id)

        # Fetch slot definitions once, pass to schedule builder
        slot_definitions = await SlotDefinitionService.get_definitions(
            profile.get("institution_id")
        )

        schedule = await FacultyHydrationService._get_schedule(faculty_id, slot_definitions)
        rosters = await FacultyHydrationService._get_rosters(cohorts)
        topics = await FacultyHydrationService._get_topics(cohorts)
        attendance_stats = await FacultyHydrationService._get_attendance_stats(rosters)

        schedule_list = FacultyHydrationService._build_schedule_flat_list(schedule)

        # Fetch slot definitions
        slot_definitions = await SlotDefinitionService.get_definitions(
            profile.get("institution_id")
        )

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
            "slot_definitions": slot_definitions or {"slots": [], "settings": {}},
            "current_server_time": datetime.now(UTC).isoformat(),
            "timezone": time_mod.current_timezone(),
        }

        payload["manifest_hash"] = compute_manifest_hash(payload)
        payload["manifest_version"] = 1

        await set_cache(f"{CACHE_ROLE}:{faculty_id}", payload)

        return payload

    @staticmethod
    async def _get_profile(faculty_id: str) -> dict[str, Any]:
        async with session_maker()() as session:
            stmt = (
                scope_select(select(User, FacultyProfile, Department), User)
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
                "institution_id": user.institution_id,
            }

    @staticmethod
    async def _get_cohorts(faculty_id: str) -> list[dict[str, Any]]:
        async with session_maker()() as session:
            stmt = (
                scope_select(
                    select(
                        TimetableSlot.section_id,
                        TimetableSlot.course_code,
                        Section.name.label("section_name"),
                        Section.academic_year,
                        Section.semester,
                        Course.name.label("course_name"),
                        Course.short_name,
                        Course.regulation_code,
                    ),
                    TimetableSlot,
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
    async def _get_schedule(
        faculty_id: str,
        slot_definitions: dict[str, Any] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        # Use pre-fetched slot definitions for break insertion
        break_slots = []
        if slot_definitions:
            break_slots = [s for s in slot_definitions.get("slots", []) if s.get("is_break")]

        async with session_maker()() as session:
            stmt = (
                scope_select(
                    select(
                        TimetableSlot,
                        Course.name.label("course_name"),
                        Section.name.label("section_name"),
                        Room.room_number,
                    ),
                    TimetableSlot,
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
                    "start_time": _time_to_str(slot.start_time),
                    "end_time": _time_to_str(slot.end_time),
                    "slot_type": slot.slot_type,
                    "is_break": False,
                    "period_number": None,
                    "period_name": None,
                    "slot_definition_id": slot.slot_definition_id,
                }

                # Enrich with slot definition data if available
                if slot.slot_definition_id and slot_definitions:
                    sd = SlotDefinitionService.resolve_slot(
                        slot.slot_definition_id, slot_definitions
                    )
                    if sd:
                        slot_data["period_number"] = sd.get("period_number")
                        slot_data["period_name"] = sd.get("period_name")

                if day_name not in schedule:
                    schedule[day_name] = []
                schedule[day_name].append(slot_data)

            # Insert break slots between class slots
            if break_slots:
                for day_name in list(schedule.keys()):
                    day_slots = schedule[day_name]
                    if len(day_slots) < 2:
                        continue

                    enriched_slots = []
                    for i, slot in enumerate(day_slots):
                        enriched_slots.append(slot)

                        # Check if there's a gap to the next slot
                        if i < len(day_slots) - 1:
                            current_end = slot.get("end_time", "")
                            next_start = day_slots[i + 1].get("start_time", "")
                            current_end_mins = _time_to_minutes(current_end)
                            next_start_mins = _time_to_minutes(next_start)

                            # Find matching break slot using minute comparison
                            for brk in break_slots:
                                brk_start = brk.get("start", "")
                                brk_end = brk.get("end", "")
                                brk_start_mins = _time_to_minutes(brk_start)
                                brk_end_mins = _time_to_minutes(brk_end)
                                if (
                                    brk_start_mins == current_end_mins
                                    and brk_end_mins == next_start_mins
                                ):
                                    # Insert break slot
                                    break_data = {
                                        "slot_id": f"break-{brk.get('id')}",
                                        "course_code": None,
                                        "course_name": None,
                                        "section_id": None,
                                        "section_name": None,
                                        "room_number": None,
                                        "room_id": None,
                                        "start_time": brk_start,
                                        "end_time": brk_end,
                                        "slot_type": "break",
                                        "is_break": True,
                                        "period_number": brk.get("period_number"),
                                        "period_name": brk.get("period_name"),
                                        "slot_definition_id": brk.get("id"),
                                    }
                                    enriched_slots.append(break_data)
                                    break

                    schedule[day_name] = enriched_slots

            return schedule

    @staticmethod
    async def _get_rosters(cohorts: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        if not cohorts:
            return {}

        rosters: dict[str, list[dict[str, Any]]] = {}
        async with session_maker()() as session:
            pairs = [(c["section_id"], c["course_code"]) for c in cohorts]
            cohort_keys = [f"{s}_{c}" for s, c in pairs]

            stmt = (
                scope_select(
                    select(
                        User.id.label("student_id"),
                        User.name,
                        User.email,
                        User.phone,
                        StudentProfile.roll_number,
                        StudentProfile.gender,
                        StudentProfile.department_id,
                        StudentProfile.father_name,
                        StudentProfile.father_phone,
                        Enrollment.section_id,
                        Enrollment.course_code,
                    ),
                    User,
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
                        "father_name": row.father_name,
                        "father_phone": row.father_phone,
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
        async with session_maker()() as session:
            course_codes = list({c["course_code"] for c in cohorts})
            if not course_codes:
                return {}

            units_stmt = scope_select(select(SyllabusUnit), SyllabusUnit).where(
                SyllabusUnit.course_code.in_(course_codes)
            )
            units_res = await session.execute(units_stmt)
            units = units_res.scalars().all()

            unit_map: dict[str, list[dict[str, Any]]] = {}
            for u in units:
                key = u.course_code
                if key not in unit_map:
                    unit_map[key] = []
                unit_map[key].append(
                    {
                        "unit_id": u.id,
                        "unit_number": u.unit_number,
                        "title": u.title,
                        "topics": u.topics or [],
                    }
                )

            section_course_pairs = [(c["section_id"], c["course_code"]) for c in cohorts]
            if section_course_pairs:
                comp_stmt = scope_select(select(TopicCompletion), TopicCompletion).where(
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
                        cohort_topics.append(
                            {
                                "name": topic_name,
                                "unit_number": unit["unit_number"],
                                "unit_title": unit["title"],
                                "is_completed": is_completed,
                            }
                        )

                topics_map[roster_key] = cohort_topics

        return topics_map

    @staticmethod
    async def _get_attendance_stats(
        rosters: dict[str, list[dict[str, Any]]],
    ) -> dict[str, dict[str, Any]]:
        if not rosters:
            return {}

        from app.models.attendance_session import AttendanceSummary

        stats_map: dict[str, dict[str, Any]] = {}
        async with session_maker()() as session:
            for roster_key, students in rosters.items():
                if not students:
                    continue

                parts = roster_key.rsplit("_", 1)
                if len(parts) != 2:
                    continue
                section_id, course_code = parts

                student_ids = [s["student_id"] for s in students]

                stmt = scope_select(
                    select(
                        AttendanceSummary.student_id,
                        AttendanceSummary.total_sessions,
                        AttendanceSummary.attended_sessions,
                        AttendanceSummary.attendance_percentage,
                    ),
                    AttendanceSummary,
                ).where(
                    AttendanceSummary.section_id == section_id,
                    AttendanceSummary.course_code == "OVERALL",
                    AttendanceSummary.student_id.in_(student_ids),
                )
                result = await session.execute(stmt)
                rows = result.all()

                student_stats = {}
                for row in rows:
                    total = row.total_sessions or 0
                    attended = row.attended_sessions or 0
                    pct = row.attendance_percentage or 0.0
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

                total_present = sum(1 for s in students if s.get("attendance_pct", 0) >= 75)
                total_at_risk = sum(1 for s in students if 0 < s.get("attendance_pct", 0) < 75)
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
