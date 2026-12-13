import logging

from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.department import Course, Department, Program, Room, Section
from app.models.enrollment import TimetableSlot
from app.models.slot_definition import SlotDefinition
from app.models.user import User
from app.services.notification.period_alert_service import PeriodAlertService
from app.services.notification.timetable_notification_service import TimetableNotificationService

logger = logging.getLogger(__name__)

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class TimetableService:
    @staticmethod
    async def list_slots(section_ids: set[str] | None = None) -> list[dict]:
        from app.core import time as time_mod
        from app.models.enrollment import TimetableOverride
        from app.services.common.timetable_override_cache import (
            get_cached_overrides,
            set_cached_overrides,
        )

        target_date = time_mod.now()
        today = target_date.date()

        # Check Redis for cached overrides first
        overrides = await get_cached_overrides(today)
        if overrides is None:
            try:
                factory = get_session_factory()
                async with factory() as session:
                    override_stmt = (
                        scope_select(select(
                            TimetableOverride.slot_id,
                            TimetableOverride.faculty_id,
                            User.name.label("faculty_name"),
                            Room.room_number,
                            TimetableOverride.room_id,
                        ), TimetableOverride)
                        .join(User, TimetableOverride.faculty_id == User.id)
                        .outerjoin(Room, TimetableOverride.room_id == Room.id)
                        .where(TimetableOverride.date == today)
                    )
                    o_res = await session.execute(override_stmt)
                    o_rows = o_res.all()
                    overrides = {
                        row.slot_id: {
                            "faculty_id": row.faculty_id,
                            "faculty_name": row.faculty_name,
                            "room_number": row.room_number,
                            "room_id": row.room_id,
                        }
                        for row in o_rows
                    }
                await set_cached_overrides(today, overrides)
            except Exception as e:
                logger.warning("Failed to query timetable overrides for today: %s", e)
                overrides = {}

        factory = get_session_factory()
        async with factory() as session:
            # Canonical department comes from the section's program, not the course
            # (courses are institution-wide and often shared across departments).
            SectionProgram = aliased(Program)
            SectionDept = aliased(Department)
            CourseDept = aliased(Department)

            stmt = (
                scope_select(select(
                    TimetableSlot.id,
                    TimetableSlot.course_code,
                    TimetableSlot.section_id,
                    TimetableSlot.room_id,
                    TimetableSlot.day_of_week,
                    TimetableSlot.start_time,
                    TimetableSlot.end_time,
                    TimetableSlot.slot_type,
                    TimetableSlot.slot_definition_id,
                    SlotDefinition.period_name.label("period_name"),
                    SlotDefinition.period_number.label("period_number"),
                    SlotDefinition.is_break.label("is_break"),
                    Course.name.label("course_name"),
                    Course.short_name.label("course_short_name"),
                    Section.name.label("section_name"),
                    Section.class_level.label("class_level"),
                    Section.term_id.label("term_id"),
                    Section.academic_year.label("academic_year"),
                    SectionProgram.code.label("program_code"),
                    SectionDept.name.label("department_name"),
                    SectionDept.code.label("department_code"),
                    CourseDept.name.label("course_department_name"),
                    CourseDept.code.label("course_department_code"),
                    User.name.label("faculty_name"),
                    Room.room_number,
                ), TimetableSlot)
                .join(Course, TimetableSlot.course_code == Course.code)
                .join(Section, TimetableSlot.section_id == Section.id)
                .outerjoin(SectionProgram, Section.program_id == SectionProgram.id)
                .outerjoin(SectionDept, SectionProgram.department_id == SectionDept.id)
                .outerjoin(CourseDept, Course.department_id == CourseDept.id)
                .join(User, TimetableSlot.faculty_id == User.id)
                .outerjoin(Room, TimetableSlot.room_id == Room.id)
                .outerjoin(SlotDefinition, TimetableSlot.slot_definition_id == SlotDefinition.id)
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            if section_ids:
                stmt = stmt.where(TimetableSlot.section_id.in_(section_ids))
            result = await session.execute(stmt)
            rows = result.all()

            def resolve_dept(row) -> tuple[str, str]:
                """Prefer section→program→department; fall back to course→department."""
                name = row.department_name or row.course_department_name or ""
                code = row.department_code or row.course_department_code or ""
                return name, code

            return [
                {
                    "id": str(row.id),
                    "course_code": row.course_code,
                    "subject_code": row.course_code,
                    "short_name": row.course_short_name,
                    "subject_name": row.course_name,
                    "section_id": row.section_id,
                    "section": row.section_name,
                    "class_level": row.class_level,
                    "term_id": row.term_id,
                    "academic_year": row.academic_year,
                    "program_code": row.program_code or "",
                    **dict(zip(("department", "department_code"), resolve_dept(row))),
                    "class_teacher": row.faculty_name or "",
                    "room": row.room_number or "",
                    "room_id": row.room_id or "",
                    "day_of_week": DAY_NAMES[row.day_of_week - 1]
                    if 1 <= row.day_of_week <= 7
                    else str(row.day_of_week),
                    "start_time": row.start_time.strftime("%H:%M") if row.start_time else "",
                    "end_time": row.end_time.strftime("%H:%M") if row.end_time else "",
                    "slot_type": row.slot_type,
                    "slot_definition_id": row.slot_definition_id,
                    "period_number": row.period_number,
                    "period_name": row.period_name,
                    "is_break": bool(row.is_break),
                    "override_faculty_id": overrides.get(row.id, {}).get("faculty_id"),
                    "override_faculty_name": overrides.get(row.id, {}).get("faculty_name"),
                    "override_room": overrides.get(row.id, {}).get("room_number"),
                    "override_room_id": overrides.get(row.id, {}).get("room_id"),
                }
                for row in rows
            ]

    @staticmethod
    async def list_slots_by_section(section_id: str) -> list[dict]:
        """List timetable slots for a specific section, with Redis caching."""
        from app.services.common.timetable_cache_service import TimetableCacheService

        # Try cache first
        cached = await TimetableCacheService.get_today_by_section(section_id)
        if cached is not None:
            return cached

        # Cache miss — query PostgreSQL
        from app.core import time as time_mod
        from app.models.enrollment import TimetableOverride
        from app.services.common.timetable_override_cache import (
            get_cached_overrides,
            set_cached_overrides,
        )

        target_date = time_mod.now()
        today = target_date.date()
        overrides = await get_cached_overrides(today)
        if overrides is None:
            overrides = {}

        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(
                    TimetableSlot.id,
                    TimetableSlot.course_code,
                    TimetableSlot.section_id,
                    TimetableSlot.room_id,
                    TimetableSlot.day_of_week,
                    TimetableSlot.start_time,
                    TimetableSlot.end_time,
                    TimetableSlot.slot_type,
                    TimetableSlot.slot_definition_id,
                    SlotDefinition.period_name.label("period_name"),
                    SlotDefinition.period_number.label("period_number"),
                    SlotDefinition.is_break.label("is_break"),
                    Course.name.label("course_name"),
                    Course.short_name.label("course_short_name"),
                    Section.class_level.label("class_level"),
                    Section.term_id.label("term_id"),
                    User.name.label("faculty_name"),
                    Room.room_number,
                ), TimetableSlot)
                .join(Course, TimetableSlot.course_code == Course.code)
                .join(Section, TimetableSlot.section_id == Section.id)
                .join(User, TimetableSlot.faculty_id == User.id)
                .outerjoin(Room, TimetableSlot.room_id == Room.id)
                .outerjoin(SlotDefinition, TimetableSlot.slot_definition_id == SlotDefinition.id)
                .where(TimetableSlot.section_id == section_id)
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            result = await session.execute(stmt)
            rows = result.all()

            slots = [
                {
                    "id": str(row.id),
                    "course_code": row.course_code,
                    "subject_code": row.course_code,
                    "short_name": row.course_short_name,
                    "subject_name": row.course_name,
                    "section_id": row.section_id,
                    "class_level": row.class_level,
                    "term_id": row.term_id,
                    "faculty_id": "",
                    "class_teacher": row.faculty_name or "",
                    "room": row.room_number or "",
                    "room_id": row.room_id or "",
                    "day_of_week": DAY_NAMES[row.day_of_week - 1]
                    if 1 <= row.day_of_week <= 7
                    else str(row.day_of_week),
                    "start_time": row.start_time.strftime("%H:%M") if row.start_time else "",
                    "end_time": row.end_time.strftime("%H:%M") if row.end_time else "",
                    "slot_type": row.slot_type,
                    "slot_definition_id": row.slot_definition_id,
                    "period_number": row.period_number,
                    "period_name": row.period_name,
                    "is_break": bool(row.is_break),
                    "override_faculty_id": overrides.get(row.id, {}).get("faculty_id"),
                    "override_faculty_name": overrides.get(row.id, {}).get("faculty_name"),
                    "override_room": overrides.get(row.id, {}).get("room_number"),
                    "override_room_id": overrides.get(row.id, {}).get("room_id"),
                }
                for row in rows
            ]

            # Cache the result
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                import json

                from app.core.redis import tenant_key
                from app.services.common.timetable_cache_service import SECTION_KEY

                # Must match the namespaced key the read path uses.
                await redis.set(
                    tenant_key(SECTION_KEY.format(section_id=section_id)),
                    json.dumps(slots),
                    ex=300,
                )

            return slots

    @staticmethod
    async def create_slot(data: dict) -> str:
        from app.services.admin.admin_service import AdminService
        from app.services.common.cache_invalidator import invalidate_timetable_slot

        # Resolve section_id: an explicit, real section wins. The department/
        # section fallback only exists for legacy clients that send no id.
        department = data.get("department")
        section_name = data.get("section")
        section_id = data.get("sectionId")
        if not section_id and department and section_name:
            factory = get_session_factory()
            async with factory() as session:
                pattern = f"{department}-{section_name}"
                stmt = (
                    scope_select(select(Section.id), Section)
                    .where((Section.id == pattern) | (Section.id.like(f"{pattern}_%")))
                    .limit(1)
                )
                res = await session.execute(stmt)
                section_id = res.scalar_one_or_none()

        if not section_id:
            section_id = f"{department}-{section_name}"

        # Placement integrity: the subject must be offered to this class.
        # The office cannot put an unconfigured subject into a timetable cell.
        from app.models.department import CourseOffering, Section
        from sqlalchemy import or_

        factory = get_session_factory()
        async with factory() as session:
            target = await session.scalar(
                scope_select(select(Section).where(Section.id == section_id), Section)
            )
            offered = await session.scalar(
                scope_select(
                    select(CourseOffering.id).where(
                        CourseOffering.course_code == data.get("subjectCode"),
                        or_(
                            CourseOffering.program_id == (target.program_id if target else None),
                            CourseOffering.program_id.is_(None),
                        ),
                        or_(
                            CourseOffering.class_level == (target.class_level if target else None),
                            CourseOffering.class_level.is_(None),
                        ),
                        or_(
                            CourseOffering.term_id == (target.term_id if target else None),
                            CourseOffering.term_id.is_(None),
                        ),
                        CourseOffering.is_active.is_(True),
                    ),
                    CourseOffering,
                ).limit(1)
            )
            if offered is None:
                raise ValueError("SUBJECT_NOT_OFFERED_FOR_CLASS")

        # Resolve room_id: an explicit real id wins; the legacy room_<number>
        # pattern is only a fallback for clients that still send a label.
        room_id = data.get("roomId")
        if not room_id:
            room_number = data.get("room")
            room_id = f"room_{room_number}" if room_number else ""

        prepared_data = {
            "section_id": section_id,
            "course_code": data.get("subjectCode"),
            "faculty_id": data.get("classTeacher"),
            "room_id": room_id,
            "day_of_week": data.get("dayOfWeek"),
            "start_time": data.get("startTime"),
            "end_time": data.get("endTime"),
            # The slot component chosen on the timetable decides the kind and
            # duration; never silently downgrade a lab to a regular class.
            "slot_type": data.get("slotType") or "regular",
            "slot_definition_id": data.get("slotDefinitionId"),
        }

        slot_id = await AdminService.create_timetable_slot(prepared_data)
        await invalidate_timetable_slot(int(slot_id))
        await TimetableNotificationService.notify_slot_changed(
            slot_id=int(slot_id),
            action="created",
        )
        return slot_id

    @staticmethod
    async def update_slot(slot_id: str, data: dict) -> None:
        from app.services.admin.admin_service import AdminService
        from app.services.common.cache_invalidator import invalidate_timetable_slot

        prepared_data = {}

        if data.get("sectionId"):
            prepared_data["section_id"] = data["sectionId"]
        else:
            department = data.get("department")
            section_name = data.get("section")
            if department and section_name:
                factory = get_session_factory()
                async with factory() as session:
                    pattern = f"{department}-{section_name}"
                    stmt = (
                        scope_select(select(Section.id), Section)
                        .where((Section.id == pattern) | (Section.id.like(f"{pattern}_%")))
                        .limit(1)
                    )
                    res = await session.execute(stmt)
                    section_id = res.scalar_one_or_none()
                    if section_id:
                        prepared_data["section_id"] = section_id

        if data.get("roomId"):
            prepared_data["room_id"] = data["roomId"]
        elif "room" in data:
            prepared_data["room_id"] = f"room_{data['room']}" if data["room"] else ""
        if "subjectCode" in data:
            prepared_data["course_code"] = data["subjectCode"]
        if "classTeacher" in data:
            prepared_data["faculty_id"] = data["classTeacher"]
        if "dayOfWeek" in data:
            prepared_data["day_of_week"] = data["dayOfWeek"]
        if "startTime" in data:
            prepared_data["start_time"] = data["startTime"]
        if "endTime" in data:
            prepared_data["end_time"] = data["endTime"]
        if "slotType" in data:
            prepared_data["slot_type"] = data["slotType"]
        if "slotDefinitionId" in data:
            prepared_data["slot_definition_id"] = data["slotDefinitionId"]

        await AdminService.update_timetable_slot(slot_id, prepared_data)
        await invalidate_timetable_slot(int(slot_id))
        await TimetableNotificationService.notify_slot_changed(
            slot_id=int(slot_id),
            action="updated",
        )

    @staticmethod
    async def delete_slot(slot_id: str) -> None:
        from app.services.admin.admin_service import AdminService
        from app.services.common.cache_invalidator import invalidate_timetable_slot

        # Invalidate before deleting, since invalidation relies on the slot existing in DB to find users
        await invalidate_timetable_slot(int(slot_id))
        await TimetableNotificationService.notify_slot_changed(
            slot_id=int(slot_id),
            action="deleted",
        )
        await AdminService.delete_timetable_slot(slot_id)

    @staticmethod
    async def create_or_update_override(
        slot_id: str, date_str: str, faculty_id: str, room_id: str | None = None
    ) -> None:
        from datetime import datetime

        from app.models.enrollment import TimetableOverride
        from app.services.common.cache_invalidator import invalidate_timetable_slot

        parsed_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        room_db_id = f"room_{room_id}" if room_id and not room_id.startswith("room_") else room_id

        factory = get_session_factory()
        async with factory() as session:
            # Look up the slot's original faculty
            slot_stmt = scope_select(select(TimetableSlot.faculty_id), TimetableSlot).where(TimetableSlot.id == int(slot_id))
            slot_res = await session.execute(slot_stmt)
            slot_original_faculty = slot_res.scalar_one_or_none()

            # Check if override already exists
            stmt = scope_select(select(TimetableOverride), TimetableOverride).where(
                TimetableOverride.slot_id == int(slot_id), TimetableOverride.date == parsed_date
            )
            res = await session.execute(stmt)
            existing = res.scalar_one_or_none()

            if existing:
                existing.faculty_id = faculty_id
                existing.room_id = room_db_id
            else:
                new_override = TimetableOverride(
                    slot_id=int(slot_id),
                    date=parsed_date,
                    faculty_id=faculty_id,
                    room_id=room_db_id,
                )
                session.add(new_override)

            await session.commit()

        # Invalidate cache for the affected slot
        await invalidate_timetable_slot(int(slot_id))
        from app.services.common.timetable_override_cache import invalidate_override_cache

        await invalidate_override_cache(parsed_date)
        await TimetableNotificationService.notify_slot_changed(
            slot_id=int(slot_id),
            action="reassigned",
            override_date=date_str,
            new_faculty_id=faculty_id,
            original_faculty_id=slot_original_faculty,
        )

        # Send FCM push notifications to affected faculty
        await PeriodAlertService._send_assigned_notification(
            slot_id=int(slot_id),
            faculty_id=faculty_id,
            date_str=date_str,
        )
        if slot_original_faculty and slot_original_faculty != faculty_id:
            await PeriodAlertService._send_reassigned_notification(
                slot_id=int(slot_id),
                original_faculty_id=slot_original_faculty,
                new_faculty_id=faculty_id,
                date_str=date_str,
            )
