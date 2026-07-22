import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, tuple_

from app.core.redis import redis_client
from app.models.board_profile import BoardProfile
from app.models.department import Course, Room, Section
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.institution import Institution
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

CACHE_ROLE = "board"
LOCK_PREFIX = "lock:hydrate:"
LOCK_TTL_SECONDS = 30  # max time to recompute hydration payload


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
        if redis_client:
            try:
                acquired = await redis_client.set(lock_key, lock_id, nx=True, ex=LOCK_TTL_SECONDS)
            except Exception:
                pass

        if not acquired and redis_client:
            # Another request holds the lock — wait briefly for it to populate cache
            for _ in range(10):
                await asyncio.sleep(0.1)
                cached = await get_cached(cache_key)
                if cached:
                    return cached
            # Cache still empty after wait — proceed to compute (stale lock)

        try:
            profile = await BoardHydrationService._get_profile(board_user_id, room_id)
            schedule = await BoardHydrationService._get_schedule(room_id)
            schedule_list = BoardHydrationService._build_schedule_flat_list(schedule)
            rosters = await BoardHydrationService._get_rosters(schedule_list)

            payload: dict[str, Any] = {
                "profile": profile,
                "schedule": schedule,
                "schedule_list": schedule_list,
                "rosters": rosters,
                "slot_definitions": {},
                "current_server_time": datetime.now(timezone.utc).isoformat(),
                "timezone": "Asia/Kolkata",
            }

            payload["manifest_hash"] = compute_manifest_hash(payload)
            payload["manifest_version"] = 1

            await set_cache(cache_key, payload)
        finally:
            # Release lock if we acquired it
            if acquired and redis_client:
                try:
                    await redis_client.delete(lock_key)
                except Exception:
                    pass

        return payload

    @staticmethod
    async def _get_profile(board_user_id: str, room_id: str) -> dict[str, Any]:
        async with get_session()() as session:
            stmt = (
                select(User, BoardProfile, Room, Institution)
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
                "institution_id": user.institution_id if user else None,
                "institution_name": institution.name if institution else None,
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
    async def _get_schedule(room_id: str) -> dict[str, list[dict[str, Any]]]:
        async with get_session()() as session:
            stmt = (
                select(
                    TimetableSlot,
                    Course.name.label("course_name"),
                    Section.name.label("section_name"),
                    Section.academic_year,
                    Section.semester,
                    User.name.label("faculty_name"),
                    Room.room_number,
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
                    "start_time": str(slot.start_time) if slot.start_time else "",
                    "end_time": str(slot.end_time) if slot.end_time else "",
                    "slot_type": slot.slot_type,
                    "class_type": slot.slot_type or "Lecture",
                }

                if day_name not in schedule:
                    schedule[day_name] = []
                schedule[day_name].append(slot_data)

            return schedule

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
    async def _get_rosters(schedule_list: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        pairs = set()
        for slot in schedule_list:
            sid = slot.get("section_id")
            cc = slot.get("course_code")
            if sid and cc:
                pairs.add((sid, cc))

        if not pairs:
            return {}

        pairs_list = list(pairs)
        rosters: dict[str, list[dict[str, Any]]] = {}

        async with get_session()() as session:
            stmt = (
                select(
                    User.id.label("student_id"),
                    User.name,
                    StudentProfile.roll_number,
                    StudentProfile.section_id,
                    Enrollment.course_code,
                )
                .join(Enrollment, User.id == Enrollment.student_id)
                .join(StudentProfile, User.id == StudentProfile.user_id)
                .where(
                    Enrollment.status == "active",
                    tuple_(StudentProfile.section_id, Enrollment.course_code).in_(pairs_list),
                )
                .order_by(User.name)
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

            for sid, cc in pairs_list:
                key = f"{sid}_{cc}"
                rosters.setdefault(key, [])

        return rosters

    @staticmethod
    async def invalidate(room_id: str) -> None:
        await invalidate_hydration_cache(CACHE_ROLE, room_id)
