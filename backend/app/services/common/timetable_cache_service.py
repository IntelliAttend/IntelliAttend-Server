"""
Timetable Cache Service — Pre-warms and caches timetable data for fast access.

Cache keys:
  timetable:today:{YYYY-MM-DD}  — Today's schedule grouped by room/section
  hydrate:student:{section_id}  — Student-facing schedule cache
"""

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.core import time as time_mod
from app.core.redis import tenant_key

logger = logging.getLogger(__name__)

# Tenant-namespaced at use time: one Redis serves every campus, and a
# section id is only unique inside its own tenant.
TODAY_KEY = "timetable:today:{date}"
SECTION_KEY = "hydrate:student:{section_id}"
WARM_LOCK = "lock:timetable:warm:{date}"
TODAY_TTL = 43200  # 12 hours
SECTION_TTL = 300  # 5 minutes

DAY_MAP = {
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
    7: "Sunday",
}


class TimetableCacheService:
    @staticmethod
    async def warm_today_schedule():
        """Pre-compute today's schedule for all rooms and sections."""
        from app.core.database import get_session_factory
        from app.core.redis import get_redis, tenant_key
        from app.core.tenancy.context import get_required_tenant

        redis = await get_redis()
        if not redis:
            logger.warning("Redis unavailable, skipping timetable warming")
            return

        # The cache is namespaced per campus, so the query that fills it
        # must be too. Without this it loaded EVERY campus's timetable into
        # every campus's cache.
        campus_id = get_required_tenant().tenant_id

        today = time_mod.today()
        today_str = today.isoformat()
        today_key = tenant_key(TODAY_KEY.format(date=today_str))

        # Acquire distributed lock
        lock_key = tenant_key(WARM_LOCK.format(date=today_str))
        acquired = await redis.set(lock_key, "1", nx=True, ex=60)
        if not acquired:
            logger.info("Timetable warming already in progress")
            return

        try:
            factory = get_session_factory()
            async with factory() as session:
                # Get today's day_of_week (1=Mon..7=Sun)
                dow = today.isoweekday()

                # Query today's timetable slots with course + room info
                result = await session.execute(
                    text("""
                    SELECT
                        ts.id, ts.course_code, ts.section_id, ts.faculty_id,
                        ts.room_id, ts.day_of_week, ts.start_time, ts.end_time, ts.slot_type,
                        c.name as course_name, c.short_name as course_short_name,
                        r.room_number,
                        u.name as faculty_name
                    FROM timetable_slots ts
                    JOIN courses c ON ts.course_code = c.code AND c.institution_id = ts.institution_id
                    LEFT JOIN rooms r ON ts.room_id = r.id AND r.institution_id = ts.institution_id
                    JOIN users u ON ts.faculty_id = u.id AND u.institution_id = ts.institution_id
                    WHERE ts.day_of_week = :dow
                      AND ts.institution_id = :campus
                    ORDER BY ts.start_time
                """),
                    {"dow": dow, "campus": campus_id},
                )

                rows = result.fetchall()

                # Group by room_id
                by_room: dict[str, list[dict[str, Any]]] = {}
                for row in rows:
                    room_id = row.room_id or "unknown"
                    slot = {
                        "slot_id": str(row.id),
                        "course_code": row.course_code,
                        "course_name": row.course_name,
                        "short_name": row.course_short_name or row.course_code,
                        "section_id": row.section_id,
                        "faculty_id": row.faculty_id,
                        "faculty_name": row.faculty_name,
                        "room_id": room_id,
                        "room_number": row.room_number or "",
                        "day_of_week": DAY_MAP.get(row.day_of_week, ""),
                        "start_time": row.start_time.strftime("%H:%M") if row.start_time else "",
                        "end_time": row.end_time.strftime("%H:%M") if row.end_time else "",
                        "slot_type": row.slot_type,
                    }
                    by_room.setdefault(room_id, []).append(slot)

                # Group by section_id
                by_section: dict[str, list[dict[str, Any]]] = {}
                for row in rows:
                    slot = {
                        "slot_id": str(row.id),
                        "course_code": row.course_code,
                        "course_name": row.course_name,
                        "short_name": row.course_short_name or row.course_code,
                        "faculty_id": row.faculty_id,
                        "faculty_name": row.faculty_name,
                        "room_id": row.room_id or "",
                        "room_number": row.room_number or "",
                        "day_of_week": DAY_MAP.get(row.day_of_week, ""),
                        "start_time": row.start_time.strftime("%H:%M") if row.start_time else "",
                        "end_time": row.end_time.strftime("%H:%M") if row.end_time else "",
                        "slot_type": row.slot_type,
                    }
                    by_section.setdefault(row.section_id, []).append(slot)

                # Write to Redis
                payload = json.dumps(
                    {
                        "by_room": by_room,
                        "by_section": by_section,
                        "date": today_str,
                        "total_slots": len(rows),
                    }
                )
                await redis.set(today_key, payload, ex=TODAY_TTL)

                # Also warm section caches
                for section_id, slots in by_section.items():
                    section_key = tenant_key(SECTION_KEY.format(section_id=section_id))
                    await redis.set(section_key, json.dumps(slots), ex=SECTION_TTL)

                logger.info(
                    "Timetable warmed: %d slots, %d rooms, %d sections for %s",
                    len(rows),
                    len(by_room),
                    len(by_section),
                    today_str,
                )
        except Exception as e:
            logger.error("Failed to warm timetable cache: %s", e)
        finally:
            await redis.delete(lock_key)

    @staticmethod
    async def get_today_by_room(room_id: str) -> list | None:
        """Get today's slots for a specific room from cache."""
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return None

        today_str = time_mod.today().isoformat()
        key = tenant_key(TODAY_KEY.format(date=today_str))
        data = await redis.get(key)
        if not data:
            return None

        payload: dict[str, Any] = json.loads(data)
        by_room: dict[str, list[dict[str, Any]]] = payload.get("by_room", {})
        return by_room.get(room_id)

    @staticmethod
    async def get_today_by_section(section_id: str) -> list | None:
        """Get today's slots for a specific section from cache."""
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return None

        # Try section cache first
        section_key = tenant_key(SECTION_KEY.format(section_id=section_id))
        data = await redis.get(section_key)
        if data:
            result: list[dict[str, Any]] = json.loads(data)
            return result

        # Fall back to today cache
        today_str = time_mod.today().isoformat()
        key = tenant_key(TODAY_KEY.format(date=today_str))
        data = await redis.get(key)
        if not data:
            return None

        payload: dict[str, Any] = json.loads(data)
        by_section: dict[str, list[dict[str, Any]]] = payload.get("by_section", {})
        return by_section.get(section_id)

    @staticmethod
    async def invalidate_today():
        """Invalidate today's timetable cache (called on slot changes)."""
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return

        today_str = time_mod.today().isoformat()
        await redis.delete(tenant_key(TODAY_KEY.format(date=today_str)))

        # Also invalidate all section caches. The pattern is namespaced, so
        # one campus cannot flush another campus's cached timetable.
        pattern = tenant_key(SECTION_KEY.format(section_id="*"))
        cursor = 0
        while True:
            cursor, keys = await redis.scan(cursor, match=pattern, count=100)
            if keys:
                await redis.delete(*keys)
            if cursor == 0:
                break

        logger.info("Timetable today cache invalidated")

    @staticmethod
    async def invalidate_section(section_id: str):
        """Invalidate a specific section's cache."""
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return

        # The key must be namespaced exactly like the write path. Deleting
        # the bare key silently missed the cache (and risked flushing a
        # key another campus owns).
        await redis.delete(tenant_key(SECTION_KEY.format(section_id=section_id)))
