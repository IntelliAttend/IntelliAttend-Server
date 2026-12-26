"""
Cache Invalidator — resolves affected users from DB changes and
triggers hydration cache invalidation + FCM silent sync pings.
"""

import logging

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.user import User
from app.services.board.board_hydration_service import BoardHydrationService
from app.services.common.hydration_base import invalidate_hydration_cache
from app.services.notification_service import NotificationService

logger = logging.getLogger(__name__)


async def invalidate_timetable_slot(slot_id: int) -> None:
    """Invalidate caches for all users affected by a timetable slot change."""
    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(TimetableSlot), TimetableSlot).where(TimetableSlot.id == slot_id)
        result = await session.execute(stmt)
        slot = result.scalar_one_or_none()
        if not slot:
            return

        await _invalidate_for_section_course(
            session,
            slot.section_id,
            slot.course_code,
            slot.faculty_id,
        )

        if slot.room_id:
            await BoardHydrationService.invalidate(slot.room_id)

        # Invalidate timetable today cache and section cache
        try:
            from app.services.common.timetable_cache_service import TimetableCacheService

            await TimetableCacheService.invalidate_today()
            await TimetableCacheService.invalidate_section(slot.section_id)
        except Exception as e:
            logger.warning("Failed to invalidate timetable cache: %s", e)


async def invalidate_section_course(section_id: str, course_code: str) -> None:
    """Invalidate caches for a specific section + course combination."""
    factory = get_session_factory()
    async with factory() as session:
        await _invalidate_for_section_course(session, section_id, course_code, None)


async def _invalidate_for_section_course(
    session,
    section_id: str,
    course_code: str,
    faculty_id: str | None,
) -> None:
    affected_users: set[str] = set()

    if faculty_id:
        affected_users.add(faculty_id)

    stmt = scope_select(select(Enrollment.student_id), Enrollment).where(
        Enrollment.section_id == section_id,
        Enrollment.course_code == course_code,
        Enrollment.status == "active",
    )
    result = await session.execute(stmt)
    for row in result.all():
        affected_users.add(row.student_id)

    fac_stmt = scope_select(select(TimetableSlot.faculty_id), TimetableSlot).where(
        TimetableSlot.section_id == section_id,
        TimetableSlot.course_code == course_code,
    )
    fac_result = await session.execute(fac_stmt)
    for row in fac_result.all():
        affected_users.add(row.faculty_id)

    for uid in affected_users:
        role = "student" if not uid.startswith("fac") else "faculty"
        await invalidate_hydration_cache(role, uid)

    room_stmt = (
        scope_select(select(TimetableSlot.room_id), TimetableSlot)
        .where(
            TimetableSlot.section_id == section_id,
            TimetableSlot.course_code == course_code,
            TimetableSlot.room_id.isnot(None),
        )
        .distinct()
    )
    room_result = await session.execute(room_stmt)
    affected_rooms = room_result.all()
    for row in affected_rooms:
        await BoardHydrationService.invalidate(row.room_id)

    await NotificationService.broadcast_invalidation(
        user_ids=list(affected_users),
        action="INVALIDATE_LOCAL_DB",
        target="timetable",
    )

    logger.info(
        "Invalidated caches for %d users + %d rooms (section=%s, course=%s)",
        len(affected_users),
        len(affected_rooms),
        section_id,
        course_code,
    )


async def invalidate_attendance_students(course_code: str, section_id: str) -> None:
    """Invalidate hydration caches for all students enrolled in a course section.

    Call this after attendance is marked so students see updated percentages.
    """
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.enrollment import Enrollment

    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(Enrollment.student_id), Enrollment).where(
            Enrollment.course_code == course_code,
            Enrollment.section_id == section_id,
            Enrollment.status == "active",
        )
        result = await session.execute(stmt)
        student_ids = [row.student_id for row in result.all()]

    if not student_ids:
        logger.debug("No active students found for %s/%s", course_code, section_id)
        return

    for uid in student_ids:
        await invalidate_hydration_cache("student", uid)

    await NotificationService.broadcast_invalidation(
        user_ids=student_ids,
        action="INVALIDATE_LOCAL_DB",
        target="attendance",
    )
    logger.info(
        "Invalidated attendance cache for %d students (%s/%s)",
        len(student_ids),
        course_code,
        section_id,
    )


async def invalidate_user(user_id: str) -> None:
    """Invalidate a single user's hydration cache + send FCM ping."""
    role = "student" if not user_id.startswith("fac") else "faculty"
    await invalidate_hydration_cache(role, user_id)
    await NotificationService.send_silent_sync_ping(user_id)
    logger.debug("Invalidated cache + FCM ping for user=%s", user_id)


async def invalidate_all_hydration() -> None:
    """Invalidate all hydration caches for the current tenant only.

    Used for global changes like slot definition time updates that affect
    every user's timetable. Devices will pick up fresh data on next poll.
    """
    from app.core.redis import redis_client as rc
    from app.core.redis import tenant_key

    if not rc:
        logger.warning("Redis not available — skipping global cache invalidation")
        return

    try:
        pattern = tenant_key("hydrate", "*")
        cursor = 0
        deleted = 0
        while True:
            cursor, keys = await rc.scan(cursor=cursor, match=pattern, count=100)
            if keys:
                await rc.delete(*keys)
                deleted += len(keys)
            if cursor == 0:
                break
        logger.info("Tenant cache invalidation: deleted %d hydrate:* keys", deleted)
    except Exception as e:
        logger.error("Tenant cache invalidation failed: %s", e)
