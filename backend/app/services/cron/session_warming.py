"""
Session Warming Service — Proactive pre-hydration for upcoming classes.

Cycle:
  1. Every morning (or on server start): scan today's timetable slots
  2. T-3 minutes before each slot: hydrate roster + devices into Redis
  3. After class ends: TTL expires, memory cleaned up automatically
  4. Next morning: cycle repeats

This ensures that when a faculty swipes to start, the roster is already
in Redis — no waiting for background hydration after ignition.

Runs as a background task in main.py.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from datetime import time as dt_time

logger = logging.getLogger(__name__)

# How many minutes before a slot to hydrate (T-3)
WARMUP_MINUTES = 3

# How far ahead to look for upcoming slots (minutes)
LOOKAHEAD_MINUTES = 10

# TTL for warmed-up data (seconds) — slightly longer than max slot duration
WARMED_TTL = 7200  # 2 hours


async def _hydrate_section_roster(section_id: str) -> int:
    """Pre-load student roster for a section into Redis.

    Returns the number of students hydrated.
    """
    try:
        from app.core import redis as redis_core
        from app.core.database import get_session_factory

        if not redis_core.redis_client:
            return 0

        cache_key = f"roster_cache:{section_id}"

        # Check if already cached
        cached = await redis_core.redis_client.smembers(cache_key)
        if cached and len(cached) > 5:
            logger.debug("Roster for %s already cached (%d students)", section_id, len(cached))
            return len(cached)

        # Fetch from database
        factory = get_session_factory()
        async with factory() as session:
            from sqlalchemy import select

            from app.models.student_profile import StudentProfile
            from app.models.user import User

            stmt = (
                select(User.id)
                .join(StudentProfile, User.id == StudentProfile.user_id)
                .where(StudentProfile.section_id == section_id)
            )
            result = await session.execute(stmt)
            roster = {row[0] for row in result.all()}

        if roster:
            await redis_core.redis_client.sadd(cache_key, *roster)
            await redis_core.redis_client.expire(cache_key, 86400)
            logger.info("Warmed roster for %s: %d students", section_id, len(roster))
            return len(roster)

        logger.warning("No students found for section %s", section_id)
        return 0
    except Exception as e:
        logger.error("Failed to warm roster for %s: %s", section_id, e)
        return 0


async def _hydrate_section_devices(section_id: str) -> int:
    """Pre-load device fingerprints for a section into Redis.

    Returns the number of devices hydrated.
    """
    try:
        from app.core import redis as redis_core
        from app.core.database import get_session_factory

        if not redis_core.redis_client:
            return 0

        cache_key = f"devices_cache:{section_id}"

        # Check if already cached
        cached = await redis_core.redis_client.hgetall(cache_key)
        if cached and len(cached) > 5:
            logger.debug("Devices for %s already cached (%d devices)", section_id, len(cached))
            return len(cached)

        # Fetch from database
        factory = get_session_factory()
        async with factory() as session:
            from sqlalchemy import select

            from app.models.department import Device
            from app.models.user import User

            stmt = (
                select(User.firebase_uid, Device.device_fingerprint)
                .join(Device, User.id == Device.user_id)
                .where(Device.status == "active")
            )
            result = await session.execute(stmt)
            device_map = {fb_uid: fp for fb_uid, fp in result.all() if fb_uid and fp}

        if device_map:
            await redis_core.redis_client.hset(cache_key, mapping=device_map)
            await redis_core.redis_client.expire(cache_key, 86400)
            logger.info("Warmed devices for %s: %d devices", section_id, len(device_map))
            return len(device_map)

        return 0
    except Exception as e:
        logger.error("Failed to warm devices for %s: %s", section_id, e)
        return 0


async def warm_slot(slot_id: str, section_id: str, room_id: str, start_time: dt_time) -> dict:
    """Pre-hydrate all data needed for a session about to start.

    Called at T-3 minutes before the slot starts.
    Returns a summary of what was hydrated.
    """
    result = {
        "slot_id": slot_id,
        "section_id": section_id,
        "room_id": room_id,
        "roster_count": 0,
        "device_count": 0,
        "success": False,
    }

    try:
        roster_count = await _hydrate_section_roster(section_id)
        device_count = await _hydrate_section_devices(section_id)

        result["roster_count"] = roster_count
        result["device_count"] = device_count
        result["success"] = True

        logger.info(
            "Slot %s warmed: section=%s room=%s roster=%d devices=%d",
            slot_id,
            section_id,
            room_id,
            roster_count,
            device_count,
        )
    except Exception as e:
        logger.error("Failed to warm slot %s: %s", slot_id, e)

    return result


async def warm_upcoming_slots() -> int:
    """Scan today's timetable and warm all slots starting within LOOKAHEAD_MINUTES.

    Returns the number of slots warmed.
    """
    try:
        from app.core.database import get_session_factory
        from app.models.enrollment import TimetableSlot

        now = datetime.now(UTC)
        # Convert to IST for timetable lookup
        ist_now = now + timedelta(hours=5, minutes=30)
        current_time = ist_now.time()
        lookahead = (
            datetime.combine(ist_now.date(), current_time) + timedelta(minutes=LOOKAHEAD_MINUTES)
        ).time()
        day_of_week = ist_now.isoweekday()

        factory = get_session_factory()
        async with factory() as session:
            from sqlalchemy import select

            stmt = select(TimetableSlot).where(
                TimetableSlot.day_of_week == day_of_week,
                TimetableSlot.start_time > current_time,
                TimetableSlot.start_time <= lookahead,
            )
            result = await session.execute(stmt)
            upcoming = result.scalars().all()

        warmed = 0
        for slot in upcoming:
            # Check if already warmed
            from app.core import redis as redis_core

            if redis_core.redis_client:
                cache_key = f"roster_cache:{slot.section_id}"
                cached = await redis_core.redis_client.smembers(cache_key)
                if cached and len(cached) > 5:
                    logger.debug("Slot %s already warmed", slot.id)
                    continue

            await warm_slot(
                slot_id=str(slot.id),
                section_id=slot.section_id,
                room_id=slot.room_id,
                start_time=slot.start_time,
            )
            warmed += 1

        if warmed > 0:
            logger.info("Warmed %d upcoming slots", warmed)
        return warmed
    except Exception as e:
        logger.error("Failed to warm upcoming slots: %s", e)
        return 0


async def warming_loop():
    """Background loop: check every minute for slots needing warmup."""
    logger.info("Session warming loop started")
    while True:
        try:
            await warm_upcoming_slots()
        except Exception as e:
            logger.error("Warming loop error: %s", e)
        await asyncio.sleep(60)  # Check every minute
