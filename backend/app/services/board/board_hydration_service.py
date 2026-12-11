import asyncio
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, tuple_

from app.core import redis as redis_core
from app.core import time as time_mod
from app.core.tenancy.repository import scope_select
from app.models.board_profile import BoardProfile
from app.models.department import Course, Room, Section
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.institution import Institution
from app.models.period_grid import Period
from app.models.student_profile import StudentProfile
from app.models.timetable_version import (
    TimetableEntry,
    TimetableEntryOverride,
    TimetableVersion,
)
from app.models.user import User
from app.services.academic.slot_definition_service import SlotDefinitionService
from app.services.common.hydration_base import (
    compute_hydration_version,
    compute_manifest_hash,
    get_cached,
    get_hydration_version,
    invalidate_hydration_cache,
    invalidate_hydration_version,
    session_maker,
    set_cache,
    set_hydration_version,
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

YEAR_LABELS = {
    1: "1st Year",
    2: "2nd Year",
    3: "3rd Year",
    4: "4th Year",
}

CACHE_ROLE = "board"
LOCK_PREFIX = "lock:hydrate:"
LOCK_TTL_SECONDS = 30  # max time to recompute hydration payload


def _extract_year_group(section_name: str) -> str | None:
    """Extract year group from section name like 'CSE_AIML_4A' -> '4th Year'."""
    match = re.search(r"(\d)[A-Za-z]$", section_name)
    if match:
        year_num = int(match.group(1))
        return YEAR_LABELS.get(year_num, f"{year_num}th Year")
    return None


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


def _parse_time_str(time_str: str) -> tuple[int, int] | None:
    """Parse HH:MM string to (hour, minute) tuple."""
    try:
        parts = time_str.split(":")
        if len(parts) == 2:
            return int(parts[0]), int(parts[1])
    except (ValueError, AttributeError):
        pass
    return None


class BoardHydrationService:
    @staticmethod
    async def get_hydration_data(board_user_id: str, room_id: str) -> dict[str, Any]:
        cache_key = f"{CACHE_ROLE}:{room_id}"
        cached = await get_cached(cache_key)
        if cached:
            return cached

        # Cache stampede prevention: distributed lock via Redis SETNX
        lock_key = f"{LOCK_PREFIX}{cache_key}"
        lock_id = str(uuid.uuid4())
        acquired = False
        if redis_core.redis_client:
            try:
                acquired = await redis_core.redis_client.set(
                    lock_key, lock_id, nx=True, ex=LOCK_TTL_SECONDS
                )
            except Exception as e:
                logger.warning("Failed to acquire hydration lock for %s: %s", cache_key, e)

        if not acquired and redis_core.redis_client:
            # Another request holds the lock — wait briefly for it to populate cache
            for _ in range(10):
                await asyncio.sleep(0.1)
                cached = await get_cached(cache_key)
                if cached:
                    return cached
            # Cache still empty after wait — proceed to compute (stale lock)

        try:
            base = await BoardHydrationService._build_hydration_base(board_user_id, room_id)

            payload: dict[str, Any] = {
                **base,
                "manifest_hash": compute_manifest_hash(base),
                "manifest_version": 1,
            }

            await set_cache(cache_key, payload)
        finally:
            # Release lock if we acquired it
            if acquired and redis_core.redis_client:
                try:
                    await redis_core.redis_client.delete(lock_key)
                except Exception as e:
                    logger.warning("Failed to release hydration lock for %s: %s", cache_key, e)

        return payload

    @staticmethod
    async def _build_hydration_base(board_user_id: str, room_id: str) -> dict[str, Any]:
        """Build the common hydration payload shared by get_hydration_data and get_hydration_package."""
        profile = await BoardHydrationService._get_profile(board_user_id, room_id)

        # Fetch slot definitions once, pass to schedule builder
        slot_definitions = await SlotDefinitionService.get_definitions(
            profile.get("institution_id")
        )

        schedule = await BoardHydrationService._get_schedule(room_id, slot_definitions)
        schedule_list = BoardHydrationService._build_schedule_flat_list(schedule)
        rosters, section_meta = await BoardHydrationService._get_rosters(schedule_list)

        # Compute actual roster count (unique students across all sections
        # in this room). This is the real student count, not a static room
        # capacity — the SmartBoard displays this as "Capacity" in settings.
        all_student_ids: set[str] = set()
        for students in rosters.values():
            for s in students:
                sid = s.get("student_id")
                if sid:
                    all_student_ids.add(sid)
        profile["capacity"] = (
            len(all_student_ids) if all_student_ids else (profile.get("capacity") or 60)
        )

        return {
            "profile": profile,
            "schedule": schedule,
            "schedule_list": schedule_list,
            "rosters": rosters,
            "sections": section_meta,
            "slot_definitions": slot_definitions or {"slots": [], "settings": {}},
            "current_server_time": datetime.now(UTC).isoformat(),
            "timezone": profile.get("timezone") or time_mod.current_timezone(),
        }

    @staticmethod
    async def _get_profile(board_user_id: str, room_id: str) -> dict[str, Any]:
        async with session_maker()() as session:
            stmt = (
                scope_select(select(User, BoardProfile, Room, Institution), User)
                .outerjoin(BoardProfile, User.id == BoardProfile.user_id)
                .outerjoin(Room, BoardProfile.room_id == Room.id)
                .outerjoin(Institution, User.institution_id == Institution.id)
                .where(User.id == board_user_id)
            )
            result = await session.execute(stmt)
            row = result.one_or_none()

            if not row:
                raise ValueError(f"User {board_user_id} not found")

            user, bp, room, institution = row
            profile: dict[str, Any] = {
                "board_id": user.id,
                "board_name": user.name or user.id,
                "room_id": room_id,
                "room_number": room.room_number if room else None,
                "building": room.building if room else None,
                "floor": room.floor if room else None,
                "capacity": room.capacity if room else 60,
                "institution_id": user.institution_id if user else None,
                "institution_name": institution.name if institution else None,
                "timezone": (
                    institution.timezone
                    if institution is not None and getattr(institution, "timezone", None)
                    else time_mod.current_timezone()
                ),
                "is_registered": user.auth_status == "active" if user else True,
            }
            if bp:
                profile.update(
                    {
                        "device_name": bp.device_name,
                        "status": bp.status,
                        "app_version": bp.app_version,
                        "screen_state": bp.screen_state,
                        "last_heartbeat_at": bp.last_heartbeat_at.isoformat()
                        if bp.last_heartbeat_at
                        else None,
                        "last_telemetry_at": bp.last_telemetry_at.isoformat()
                        if bp.last_telemetry_at
                        else None,
                        # OS & system
                        "os_name": bp.os_name,
                        "os_version": bp.os_version,
                        "firmware_version": bp.firmware_version,
                        # Hardware identity
                        "brand": bp.brand,
                        "model": bp.model,
                        "hardware_fingerprint": bp.hardware_fingerprint,
                        "motherboard_serial": bp.motherboard_serial,
                        "disk_serial": bp.disk_serial,
                        # CPU
                        "cpu_id": bp.cpu_id,
                        "cpu_model": bp.cpu_model,
                        "cpu_cores": bp.cpu_cores,
                        "cpu_arch": bp.cpu_arch,
                        # Memory
                        "ram_gb": bp.ram_gb,
                        "ram_total_gb": bp.ram_total_gb,
                        # Storage
                        "storage_type": bp.storage_type,
                        "storage_total_gb": bp.storage_total_gb,
                        # Network
                        "mac_address": bp.mac_address,
                        "network_wifi_mac": bp.network_wifi_mac,
                        "network_ip": bp.network_ip,
                        # Display
                        "screen_resolution": bp.screen_resolution,
                        "screen_size_inch": bp.screen_size_inch,
                        "touch_capable": bp.touch_capable,
                        # Live telemetry
                        "cpu_load_percent": bp.cpu_load_percent,
                        "memory_usage_mb": bp.memory_usage_mb,
                        "storage_free_gb": bp.storage_free_gb,
                        "ram_free_gb": bp.ram_free_gb,
                        "network_latency_ms": bp.network_latency_ms,
                    }
                )
            return profile

    @staticmethod
    async def _get_versioned_schedule(
        room_id: str,
    ) -> dict[str, list[dict[str, Any]]]:
        """Weekly schedule from published timetable versions, or empty.

        Overrides for today are folded into today's rows so a substitute
        appears on the board without waiting for a new version.
        """
        today = time_mod.now().date()
        async with session_maker()() as session:
            rows = (
                await session.execute(
                    scope_select(
                        select(
                            TimetableEntry,
                            TimetableVersion.section_id,
                            Section.name.label("section_name"),
                            Course.name.label("course_name"),
                            User.name.label("faculty_name"),
                            Room.room_number,
                            Period.start_time,
                            Period.end_time,
                            Period.label.label("period_name"),
                            Period.kind.label("period_kind"),
                        ),
                        TimetableVersion,
                    )
                    .join(TimetableEntry, TimetableEntry.version_id == TimetableVersion.id)
                    .join(Section, TimetableVersion.section_id == Section.id)
                    .outerjoin(Course, TimetableEntry.course_code == Course.code)
                    .outerjoin(User, TimetableEntry.faculty_id == User.id)
                    .outerjoin(Room, TimetableEntry.room_id == Room.id)
                    .outerjoin(Period, TimetableEntry.period_id == Period.id)
                    .where(
                        TimetableVersion.status == "published",
                        TimetableEntry.room_id == room_id,
                    )
                    .order_by(TimetableEntry.day_of_week, Period.start_time)
                )
            ).all()
            if not rows:
                return {}

            entry_ids = [row[0].id for row in rows]
            overrides = (
                await session.execute(
                    select(TimetableEntryOverride).where(
                        TimetableEntryOverride.entry_id.in_(entry_ids),
                        TimetableEntryOverride.date == today,
                        TimetableEntryOverride.status == "active",
                    )
                )
            ).scalars().all()
            override_map = {row.entry_id: row for row in overrides}
            substitute_ids = {row.faculty_id for row in overrides if row.faculty_id}
            names: dict[str, str] = {}
            if substitute_ids:
                user_rows = await session.execute(
                    scope_select(select(User.id, User.name), User).where(
                        User.id.in_(substitute_ids)
                    )
                )
                names = {row[0]: row[1] for row in user_rows.all()}

        schedule: dict[str, list[dict[str, Any]]] = {}
        for (
            entry,
            section_id,
            section_name,
            course_name,
            faculty_name,
            room_number,
            start_time,
            end_time,
            period_name,
            period_kind,
        ) in rows:
            day_name = DAY_NAMES.get(entry.day_of_week, "unknown")
            override = override_map.get(entry.id) if entry.day_of_week == today.isoweekday() else None
            effective_faculty = (override.faculty_id if override and override.faculty_id else entry.faculty_id)
            effective_name = (
                names.get(effective_faculty, effective_faculty)
                if override and override.faculty_id
                else faculty_name
            )
            schedule.setdefault(day_name, []).append(
                {
                    "slot_id": f"tt-{entry.id}",
                    "course_code": entry.course_code,
                    "course_name": course_name,
                    "subject_code": entry.course_code,
                    "subject_name": course_name or entry.course_code,
                    "section_id": section_id,
                    "section_name": section_name,
                    "faculty_id": effective_faculty,
                    "faculty_name": effective_name or "",
                    "faculty_emails": [effective_name] if effective_name else [],
                    "room_number": (override.room_id if override and override.room_id else room_number) or entry.room_id or "",
                    "room_id": (override.room_id if override and override.room_id else entry.room_id),
                    "day_of_week": day_name,
                    "start_time": _time_to_str(start_time) if start_time else "",
                    "end_time": _time_to_str(end_time) if end_time else "",
                    "slot_type": entry.slot_type,
                    "class_type": entry.slot_type or "Lecture",
                    "is_break": period_kind == "break",
                    "period_number": entry.period_number,
                    "period_name": period_name,
                    "slot_definition_id": None,
                }
            )
        return schedule

    @staticmethod
    def _insert_break_slots(
        schedule: dict[str, list[dict[str, Any]]],
        break_slots: list[dict[str, Any]],
    ) -> dict[str, list[dict[str, Any]]]:
        if not break_slots:
            return schedule
        for day_name in list(schedule.keys()):
            day_slots = schedule[day_name]
            if len(day_slots) < 2:
                continue
            enriched_slots = []
            for i, slot in enumerate(day_slots):
                enriched_slots.append(slot)
                if i >= len(day_slots) - 1:
                    continue
                current_end_mins = _time_to_minutes(slot.get("end_time", ""))
                next_start_mins = _time_to_minutes(day_slots[i + 1].get("start_time", ""))
                for brk in break_slots:
                    brk_start = brk.get("start", "")
                    brk_end = brk.get("end", "")
                    if (
                        _time_to_minutes(brk_start) == current_end_mins
                        and _time_to_minutes(brk_end) == next_start_mins
                    ):
                        enriched_slots.append(
                            {
                                "slot_id": f"break-{brk.get('id')}",
                                "course_code": None,
                                "course_name": None,
                                "subject_code": None,
                                "subject_name": None,
                                "section_id": None,
                                "section_name": None,
                                "faculty_id": None,
                                "faculty_name": None,
                                "faculty_emails": [],
                                "room_number": None,
                                "room_id": None,
                                "day_of_week": day_name,
                                "start_time": brk_start,
                                "end_time": brk_end,
                                "slot_type": "break",
                                "class_type": "Break",
                                "is_break": True,
                                "period_number": brk.get("period_number"),
                                "period_name": brk.get("period_name"),
                                "slot_definition_id": brk.get("id"),
                            }
                        )
                        break
            schedule[day_name] = enriched_slots
        return schedule

    @staticmethod
    async def _get_schedule(
        room_id: str,
        slot_definitions: dict[str, Any] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        # Use pre-fetched slot definitions for break insertion
        break_slots = []
        if slot_definitions:
            break_slots = [s for s in slot_definitions.get("slots", []) if s.get("is_break")]

        versioned = await BoardHydrationService._get_versioned_schedule(room_id)
        if versioned:
            return BoardHydrationService._insert_break_slots(versioned, break_slots)

        async with session_maker()() as session:
            stmt = (
                scope_select(
                    select(
                        TimetableSlot,
                        Course.name.label("course_name"),
                        Section.name.label("section_name"),
                        Section.academic_year,
                        Section.semester,
                        User.name.label("faculty_name"),
                        Room.room_number,
                    ),
                    TimetableSlot,
                )
                .join(Course, TimetableSlot.course_code == Course.code)
                .join(Section, TimetableSlot.section_id == Section.id)
                .outerjoin(User, TimetableSlot.faculty_id == User.id)
                .outerjoin(Room, TimetableSlot.room_id == Room.id)
                .where(TimetableSlot.room_id == room_id)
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
                    "subject_code": slot.course_code,
                    "subject_name": row.course_name or slot.course_code,
                    "section_id": slot.section_id,
                    "section_name": row.section_name,
                    "faculty_id": slot.faculty_id,
                    "faculty_name": row.faculty_name or "",
                    "faculty_emails": [row.faculty_name] if row.faculty_name else [],
                    "room_number": row.room_number or slot.room_id or "",
                    "room_id": slot.room_id,
                    "day_of_week": day_name,
                    "start_time": _time_to_str(slot.start_time),
                    "end_time": _time_to_str(slot.end_time),
                    "slot_type": slot.slot_type,
                    "class_type": slot.slot_type or "Lecture",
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

            return BoardHydrationService._insert_break_slots(schedule, break_slots)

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
    async def _ensure_section_enrollments(session: Any, pairs_list: list[tuple[str, str]]) -> None:
        """Auto-enroll students who are in a section's student_profiles but
        missing from the enrollments table for courses in the timetable.

        This is idempotent — uses INSERT ... ON CONFLICT DO NOTHING.
        """
        from sqlalchemy import text as sa_text

        # Build a map of section_id -> set of course_codes from timetable pairs
        section_courses: dict[str, set[str]] = {}
        for sid, cc in pairs_list:
            section_courses.setdefault(sid, set()).add(cc)

        if not section_courses:
            return

        section_ids = list(section_courses.keys())

        # Find students in student_profiles for these sections who are
        # missing enrollments for any of the section's courses.
        rows_result = await session.execute(
            sa_text(
                """
                SELECT sp.user_id, sp.section_id
                FROM student_profiles sp
                WHERE sp.section_id = ANY(:section_ids)
                AND sp.user_id NOT IN (
                    SELECT e.student_id FROM enrollments e
                    WHERE e.section_id = sp.section_id
                    AND e.status = 'active'
                )
                """
            ),
            {"section_ids": section_ids},
        )
        missing = rows_result.all()

        if not missing:
            return

        # Get academic_year and semester from existing enrollments for these sections
        info_result = await session.execute(
            sa_text(
                """
                SELECT DISTINCT section_id, academic_year, semester
                FROM enrollments
                WHERE section_id = ANY(:section_ids) AND status = 'active'
                """
            ),
            {"section_ids": section_ids},
        )
        section_info: dict[str, tuple[str, str]] = {}
        for row in info_result.all():
            section_info[row[0]] = (row[1], row[2])

        # Get courses from timetable for these sections (fallback if no
        # existing enrollments to derive academic_year from)
        timetable_result = await session.execute(
            sa_text(
                """
                SELECT DISTINCT section_id, course_code
                FROM timetable_slots
                WHERE section_id = ANY(:section_ids)
                """
            ),
            {"section_ids": section_ids},
        )
        timetable_courses: dict[str, set[str]] = {}
        for row in timetable_result.all():
            timetable_courses.setdefault(row[0], set()).add(row[1])

        # Merge timetable courses with pairs_list courses
        for sid, cc in pairs_list:
            timetable_courses.setdefault(sid, set()).add(cc)

        created = 0
        for user_id, section_id in missing:
            courses = timetable_courses.get(section_id, set())
            year_sem = section_info.get(section_id)
            if not year_sem:
                # Fallback: derive from section table
                sec_result = await session.execute(
                    sa_text("SELECT academic_year, semester FROM sections WHERE id = :sid"),
                    {"sid": section_id},
                )
                sec_row = sec_result.first()
                if sec_row:
                    year_sem = (sec_row[0], sec_row[1])
                else:
                    year_sem = ("2026-27", "I-Sem")

            academic_year, semester = year_sem

            for course_code in courses:
                await session.execute(
                    sa_text(
                        """
                        INSERT INTO enrollments
                            (student_id, course_code, section_id,
                             academic_year, semester, status, enrolled_at)
                        VALUES
                            (:student_id, :course_code, :section_id,
                             :academic_year, :semester, 'active', NOW())
                        ON CONFLICT DO NOTHING
                        """
                    ),
                    {
                        "student_id": user_id,
                        "course_code": course_code,
                        "section_id": section_id,
                        "academic_year": academic_year,
                        "semester": semester,
                    },
                )
                created += 1

        if created:
            await session.commit()
            logger.info(
                "Auto-enrolled %d missing section enrollments across %d students",
                created,
                len(missing),
            )

    @staticmethod
    async def _get_rosters(
        schedule_list: list[dict[str, Any]],
    ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
        pairs: set[tuple[str, str]] = set()
        for slot in schedule_list:
            sid = slot.get("section_id")
            cc = slot.get("course_code")
            if sid and cc:
                pairs.add((sid, cc))

        if not pairs:
            return {}, {}

        pairs_list = list(pairs)
        rosters: dict[str, list[dict[str, Any]]] = {}
        section_meta: dict[str, dict[str, Any]] = {}

        async with session_maker()() as session:
            # Auto-enroll: ensure every student in the section has enrollments
            # for all courses in the timetable. This handles students added to
            # a section after the initial enrollment import.
            await BoardHydrationService._ensure_section_enrollments(session, pairs_list)

            # Fetch section metadata for all sections in the schedule
            section_ids = {sid for sid, _ in pairs_list}
            sec_stmt = scope_select(
                select(
                    Section.id,
                    Section.name,
                    Section.academic_year,
                    Section.semester,
                ),
                Section,
            ).where(Section.id.in_(section_ids))
            sec_result = await session.execute(sec_stmt)
            for sec_row in sec_result.all():
                sid, name, year, sem = sec_row
                section_meta[sid] = {
                    "section_id": sid,
                    "section_name": name,
                    "academic_year": year,
                    "semester": sem,
                    "year_group": _extract_year_group(name),
                }

            stmt = (
                scope_select(
                    select(
                        User.id.label("student_id"),
                        User.name,
                        StudentProfile.roll_number,
                        StudentProfile.section_id,
                        Enrollment.course_code,
                        Section.name.label("section_name"),
                        Section.academic_year,
                    ),
                    User,
                )
                .join(Enrollment, User.id == Enrollment.student_id)
                .join(StudentProfile, User.id == StudentProfile.user_id)
                .join(Section, StudentProfile.section_id == Section.id)
                .where(
                    Enrollment.status == "active",
                    tuple_(StudentProfile.section_id, Enrollment.course_code).in_(pairs_list),
                )
                .order_by(User.name)
            )
            result = await session.execute(stmt)

            for row in result.all():
                key = f"{row.section_name}_{row.course_code}"
                if key not in rosters:
                    rosters[key] = []
                rosters[key].append(
                    {
                        "student_id": row.student_id,
                        "name": row.name,
                        "roll_number": row.roll_number,
                        "section_id": row.section_id,
                        "section_name": row.section_name,
                        "academic_year": row.academic_year,
                        "year_group": section_meta.get(row.section_id, {}).get("year_group"),
                    }
                )

            for sid, cc in pairs_list:
                sec = section_meta.get(sid, {})
                key = f"{sec.get('section_name', sid)}_{cc}"
                rosters.setdefault(key, [])

        return rosters, section_meta

    @staticmethod
    async def invalidate(room_id: str) -> None:
        await invalidate_hydration_cache(CACHE_ROLE, room_id)
        await invalidate_hydration_version(room_id)

    @staticmethod
    async def get_hydration_version_info(room_id: str) -> dict[str, Any] | None:
        """Return the current hydration version for a room.

        The board calls this on every boot. If the version hasn't changed,
        it uses its local data. If changed, it downloads the full package.
        """
        return await get_hydration_version(room_id)

    @staticmethod
    async def get_hydration_package(board_user_id: str, room_id: str) -> dict[str, Any]:
        """Build the full hydration package for a SmartBoard.

        Contains everything the board needs for one class period:
        - Profile (board identity, room info)
        - Timetable (all slots for this room, grouped by day, including breaks)
        - Rosters (students per section+course)
        - Sections (metadata: name, academic_year, semester)
        - Slot definitions (institution-wide time grid)
        - Version info for cache validation

        Uses the shared _build_hydration_base method for common payload building.
        """
        base = await BoardHydrationService._build_hydration_base(board_user_id, room_id)

        # Compute version from content hash
        content_for_hash = {
            "schedule": base["schedule"],
            "rosters": {k: len(v) for k, v in base["rosters"].items()},
            "room_id": room_id,
        }
        timetable_hash = compute_manifest_hash(content_for_hash)
        total_students = sum(len(v) for v in base["rosters"].values())

        version_info = compute_hydration_version(room_id, timetable_hash, total_students)
        checksum = compute_manifest_hash(content_for_hash)

        # Store version in Redis for future version checks
        version_data = {
            "version": version_info,
            "checksum": checksum,
            "generated_at": datetime.now(UTC).isoformat(),
            "room_id": room_id,
        }
        await set_hydration_version(room_id, version_data)

        return {
            "version": version_info,
            "generated_at": datetime.now(UTC).isoformat(),
            "checksum": checksum,
            "board_id": board_user_id,
            "room_id": room_id,
            **base,
        }
