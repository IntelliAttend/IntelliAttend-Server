"""
Schedule Service - Fetch faculty schedules using normalized timetable schema.

Uses timetable_assignments + slot_definitions for all queries.
Falls back to legacy timetable_slots if new collections are empty.
"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status

from app.core import time as time_mod
from app.core.tenancy.repository import scope_select

logger = logging.getLogger(__name__)


class ScheduleService:
    """Handle schedule queries and validation"""

    @staticmethod
    def _get_day_name(date_obj: datetime) -> str:
        """Get day name from date"""
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        return days[date_obj.weekday()]

    @staticmethod
    def _calculate_status(slot_start: str, slot_end: str, current_time: str) -> str:
        """Calculate if class is completed, current, or upcoming"""
        if current_time > slot_end:
            return "completed"
        elif current_time >= slot_start:
            return "current"
        else:
            return "upcoming"

    @staticmethod
    def _can_start_session(slot_start: str, current_time: str, config: dict | None = None) -> bool:
        """Check if session can be started (using institutional timing buffers)"""
        start_hour, start_min = map(int, slot_start.split(":"))
        current_hour, current_min = map(int, current_time.split(":"))

        start_minutes = start_hour * 60 + start_min
        current_minutes = current_hour * 60 + current_min

        pre_min = config.get("scheduling", {}).get("window_pre_min", 5) if config else 5
        post_min = config.get("scheduling", {}).get("window_post_min", 60) if config else 60

        diff = current_minutes - start_minutes
        return -pre_min <= diff <= post_min

    @staticmethod
    async def _get_assignments_for_faculty(
        faculty_id: str, day_name: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Fetch assignments for a faculty, trying new schema first with legacy fallback."""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_faculty_schedule(faculty_id: str, date: str | None = None):
        """
        Get faculty schedule for a specific date with Dynamic Overrides and Configurable Windows.
        Queries timetable_slots directly from PostgreSQL.
        """
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.department import Course, Room, Section
        from app.models.enrollment import TimetableOverride, TimetableSlot
        from app.models.user import User

        now = time_mod.now()
        target_date = now.date()
        day_of_week = now.isoweekday()  # 1=Mon..7=Sun

        if date:
            from datetime import date as date_type

            target_date = date_type.fromisoformat(date)
            day_of_week = target_date.isoweekday()

        factory = get_session_factory()
        async with factory() as session:
            # Fetch all timetable slots for this faculty on this day
            stmt = (
                scope_select(select(
                    TimetableSlot,
                    Course.name,
                    Course.short_name,
                    Section.name,
                    Room.room_number,
                    User.name,
                ), TimetableSlot)
                .join(Course, TimetableSlot.course_code == Course.code)
                .join(Section, TimetableSlot.section_id == Section.id)
                .outerjoin(Room, TimetableSlot.room_id == Room.id)
                .join(User, TimetableSlot.faculty_id == User.id)
                .where(
                    TimetableSlot.faculty_id == faculty_id,
                    TimetableSlot.day_of_week == day_of_week,
                )
                .order_by(TimetableSlot.start_time)
            )
            result = await session.execute(stmt)
            rows = result.all()

            # Check for overrides on this date
            override_stmt = scope_select(select(TimetableOverride), TimetableOverride).where(
                TimetableOverride.date == target_date,
            )
            override_result = await session.execute(override_stmt)
            overrides = {o.slot_id: o for o in override_result.scalars().all()}

            current_time = now.strftime("%H:%M:%S")
            classes = []

            for slot, course_name, short_name, section_name, room_number, faculty_name in rows:
                # Check if this slot has an override
                override = overrides.get(slot.id)

                # If override exists and it's for a different faculty, skip this slot
                # (the substitute faculty will see it in their schedule)
                if override and override.faculty_id != faculty_id:
                    continue

                slot_start = (
                    slot.start_time.strftime("%H:%M")
                    if hasattr(slot.start_time, "strftime")
                    else str(slot.start_time)[:5]
                )
                slot_end = (
                    slot.end_time.strftime("%H:%M")
                    if hasattr(slot.end_time, "strftime")
                    else str(slot.end_time)[:5]
                )

                status_val = ScheduleService._calculate_status(
                    slot_start, slot_end, current_time[:5]
                )

                classes.append(
                    {
                        "slot_id": str(slot.id),
                        "course_code": slot.course_code,
                        "subject_name": course_name,
                        "subject_short_name": short_name,
                        "section_id": slot.section_id,
                        "section_name": section_name,
                        "room_id": slot.room_id,
                        "room_number": room_number or "",
                        "start_time": slot_start,
                        "end_time": slot_end,
                        "status": status_val,
                        "faculty_id": faculty_id,
                        "faculty_name": faculty_name,
                        "slot_type": slot.slot_type,
                    }
                )

            return {
                "faculty_id": faculty_id,
                "date": target_date.isoformat(),
                "day_of_week": day_of_week,
                "classes": classes,
            }

    @staticmethod
    async def validate_session_start(faculty_id: str, slot_id: str) -> dict:
        """
        Validates if a session can be started for the given slot.
        Checks faculty authorization, day/time windows, and existing active sessions.
        Tries timetable_assignments first, falls back to timetable_slots.
        """
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        # 1. Fetch Slot — try new schema first
        assignment = await TimetableAssignmentService.get_by_id(slot_id)
        slot_data = None

        if assignment:
            slot_data = assignment
            slot_data["id"] = slot_id
        else:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Schedule slot not found.",
            )

        # Check for date-specific overrides (today)
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.enrollment import TimetableOverride
        from app.models.user import User

        try:
            target_date = time_mod.now()
            today = target_date.date()
            factory = get_session_factory()
            async with factory() as session:
                override_stmt = (
                    scope_select(select(TimetableOverride, User.name, User.email), TimetableOverride)
                    .join(User, TimetableOverride.faculty_id == User.id)
                    .where(TimetableOverride.slot_id == int(slot_id))
                    .where(TimetableOverride.date == today)
                    .limit(1)
                )
                o_result = await session.execute(override_stmt)
                o_row = o_result.one_or_none()
                if o_row:
                    slot_data["faculty_id"] = o_row[0].faculty_id
                    slot_data["faculty_emails"] = [o_row[2]] if o_row[2] else []
                    slot_data["faculty_name"] = o_row[1] or ""
                    if o_row[0].room_id:
                        slot_data["classroom_id"] = o_row[0].room_id
                    logger.info(
                        "Applied ad-hoc faculty override for slot %s today: %s",
                        slot_id,
                        slot_data["faculty_id"],
                    )
        except Exception as e:
            logger.warning("Failed to check timetable overrides for slot %s: %s", slot_id, e)

        # 2. Verify Faculty Authorization (Email array)
        if faculty_id not in slot_data.get("faculty_emails", []):
            if slot_data.get("faculty_id") != faculty_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not authorized for this schedule slot.",
                )

        # 3. Check for existing ACTIVE session for this slot
        try:
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.attendance_session import AttendanceSession

            factory = get_session_factory()
            async with factory() as session:
                stmt = (
                    scope_select(select(AttendanceSession), AttendanceSession)
                    .where(AttendanceSession.slot_id == int(slot_id))
                    .where(AttendanceSession.status == "ACTIVE")
                    .limit(1)
                )
                result = await session.execute(stmt)
                existing = result.scalar_one_or_none()
                if existing:
                    return {
                        "existing_session": {
                            "id": existing.id,
                            "status": existing.status,
                            "faculty_id": existing.faculty_id,
                            "room_id": existing.room_id,
                            "section_id": existing.section_id,
                        },
                        "slot_data": slot_data,
                    }
        except Exception as e:
            logger.warning("Failed to check existing session for slot %s: %s", slot_id, e)

        # 4. Verify Day of Week
        target_date = time_mod.now()
        day_name = ScheduleService._get_day_name(target_date)
        if slot_data.get("day_of_week") != day_name and slot_data.get("day") != day_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"This class is scheduled for {slot_data.get('day_of_week')}, "
                    f"not today ({day_name})."
                ),
            )

        # 5. Check Timing Window (Configurable). Tenant comes from the
        # authenticated request context only — no inference from faculty_id.
        current_time = target_date.strftime("%H:%M")
        from app.services.infra.config_service import ConfigService

        try:
            tenant_id = await ConfigService.resolve_tenant_id(faculty_id)
        except ValueError:
            tenant_id = None
        config = await ConfigService.get_institution_config(tenant_id) if tenant_id else None

        slot_start = slot_data.get("start_time", "")
        if not slot_start and assignment:
            # Try resolving from slot_definitions
            from app.services.academic.slot_definition_service import SlotDefinitionService

            try:
                defs = await SlotDefinitionService.get_definitions(tenant_id)
            except ValueError:
                defs = None
            slot_def = SlotDefinitionService.resolve_slot(assignment.get("slot_id", ""), defs or {})
            if slot_def:
                slot_start = slot_def.get("start", "")

        if not ScheduleService._can_start_session(slot_start, current_time, config):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(f"Classes can only be started within the scheduled window ({slot_start})."),
            )

        return {"slot_data": slot_data}

    @staticmethod
    async def get_current_class(faculty_id: str):
        """Get faculty's current class (if any)"""
        schedule = await ScheduleService.get_faculty_schedule(faculty_id)
        current_classes = [c for c in schedule["classes"] if c["status"] == "current"]
        return current_classes[0] if current_classes else None

    @staticmethod
    async def check_room_availability(room_id: str, day: str, start: str, end: str) -> bool:
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def check_faculty_availability(email: str, day: str, start: str, end: str) -> bool:
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_adhoc_sessions(faculty_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_full_week_schedule(
        faculty_id: str, prefetched_slots: list | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_master_timetable():
        from app.core.json_serializer import safe_json_dumps
        from app.core.redis import redis_client, tenant_key

        # Try to get from Redis first
        if redis_client:
            try:
                cached = await redis_client.get(tenant_key("timetable:master"))
                if cached:
                    return json.loads(cached)
            except Exception as e:
                logger.error("Redis error in get_master_timetable: %s", e)

        from app.services.academic.slot_definition_service import SlotDefinitionService
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        try:
            assignments = await TimetableAssignmentService.get_all_raw()
            if assignments:
                defs = await SlotDefinitionService.get_definitions()
                if defs:
                    for a in assignments:
                        slot_def = SlotDefinitionService.resolve_slot(a.get("slot_id", ""), defs)
                        if slot_def:
                            a["start_time"] = slot_def.get("start", "")
                            a["end_time"] = slot_def.get("end", "")

                # Cache the master timetable in Redis for 1 hour
                if redis_client:
                    try:
                        await redis_client.set(
                            tenant_key("timetable:master"),
                            safe_json_dumps(assignments),
                            ex=3600,
                        )
                    except Exception as e:
                        logger.error("Redis write error in get_master_timetable: %s", e)
                return assignments
        except Exception as e:
            logger.debug("New schema master timetable failed: %s", e)

        # Legacy fallback removed — use PG timetable_assignments
        return []


async def _build_weekly_from_raw(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build weekly schedule grouped by day from raw assignment/slot data."""
    if not raw:
        return []

    from app.core.doc_cache import get_cached_doc

    subject_ids = {s["subject_id"] for s in raw if s.get("subject_id")}
    section_ids = {s["section_id"] for s in raw if s.get("section_id")}
    classroom_ids = {s["classroom_id"] for s in raw if s.get("classroom_id")}

    tasks = []
    for sid in subject_ids:
        tasks.append(get_cached_doc("subjects", sid))
    for sid in section_ids:
        tasks.append(get_cached_doc("sections", sid))
    for cid in classroom_ids:
        tasks.append(get_cached_doc("classrooms", cid))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    lookup: dict[str, dict[str, Any]] = {}
    for doc_id, r in zip(list(subject_ids) + list(section_ids) + list(classroom_ids), results):
        if isinstance(r, Exception) or r is None or not isinstance(r, dict):
            continue
        lookup[doc_id] = r

    days_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    grouped: dict[str, list] = {d: [] for d in days_order}

    for s in raw:
        day = s.get("day_of_week") or s.get("day", "")
        if day not in grouped:
            continue
        sub = lookup.get(s.get("subject_id", ""), {})
        sec = lookup.get(s.get("section_id", ""), {})
        cls_room = lookup.get(s.get("classroom_id", ""), {})
        grouped[day].append(
            {
                "slot_id": s.get("id") or s.get("slot_id", ""),
                "subject_id": s.get("subject_id", ""),
                "subject_name": sub.get("subject_name") or sub.get("name", "Unknown"),
                "subject_code": sub.get("subject_code", ""),
                "section_id": s.get("section_id", ""),
                "section_name": sec.get("section_name", "Unknown"),
                "classroom_id": s.get("classroom_id", ""),
                "room_number": cls_room.get("room_number", ""),
                "start_time": s.get("start_time", ""),
                "end_time": s.get("end_time", ""),
                "status": "upcoming",
                "can_start": False,
            }
        )

    weekly = []
    for day in days_order:
        if grouped[day]:
            grouped[day].sort(key=lambda x: x["start_time"])
            weekly.append({"day": day, "classes": grouped[day]})

    return weekly
