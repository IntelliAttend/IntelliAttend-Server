"""
Timetable Notification Service

Dispatches real-time WebSocket events when timetable slots or overrides
are created, updated, deleted, or reassigned. Pushes to:
  - faculty:{faculty_id}   — affected faculty
  - board:{board_id}       — SmartBoard in the affected room
  - section:{section_code} — enrolled students
"""

import json
import logging
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.board_profile import BoardProfile
from app.models.enrollment import Enrollment, TimetableSlot

logger = logging.getLogger(__name__)

EventAction = Literal["created", "updated", "deleted", "reassigned"]


class TimetableNotificationService:
    @staticmethod
    async def notify_slot_changed(
        slot_id: int,
        action: EventAction,
        override_date: str | None = None,
        new_faculty_id: str | None = None,
        original_faculty_id: str | None = None,
    ) -> None:
        """Push real-time WS event + invalidate caches for a timetable change."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(TimetableSlot), TimetableSlot).where(TimetableSlot.id == slot_id)
            result = await session.execute(stmt)
            slot = result.scalar_one_or_none()
            if not slot:
                logger.warning("notify_slot_changed: slot_id=%s not found", slot_id)
                return

            # Build the event payload
            event = _build_event(slot, action, override_date, new_faculty_id)

            # Collect affected targets
            targets = await _resolve_targets(
                session, slot, action, new_faculty_id, original_faculty_id
            )

        # Dispatch to all targets (outside DB session)
        await _dispatch(event, targets)

        # Invalidate hydration caches
        await _invalidate_caches(slot, targets)


async def _resolve_targets(
    session,
    slot: TimetableSlot,
    action: EventAction,
    new_faculty_id: str | None,
    original_faculty_id: str | None,
) -> dict:
    """Resolve WS rooms + user IDs affected by this change."""
    faculty_ids: set[str] = set()
    student_ids: set[str] = set()
    board_ids: set[str] = set()

    if action == "reassigned":
        if new_faculty_id:
            faculty_ids.add(new_faculty_id)
        if original_faculty_id:
            faculty_ids.add(original_faculty_id)
    else:
        faculty_ids.add(slot.faculty_id)

    if slot.room_id:
        board_stmt = scope_select(select(BoardProfile.user_id), BoardProfile).where(
            BoardProfile.room_id == slot.room_id,
            BoardProfile.status == "active",
        )
        board_result = await session.execute(board_stmt)
        for row in board_result.all():
            board_ids.add(row.user_id)

    if slot.section_id:
        enroll_stmt = scope_select(select(Enrollment.student_id), Enrollment).where(
            Enrollment.section_id == slot.section_id,
            Enrollment.course_code == slot.course_code,
            Enrollment.status == "active",
        )
        enroll_result = await session.execute(enroll_stmt)
        for row in enroll_result.all():
            student_ids.add(row.student_id)

        other_stmt = scope_select(select(TimetableSlot.faculty_id), TimetableSlot).where(
            TimetableSlot.section_id == slot.section_id,
            TimetableSlot.course_code == slot.course_code,
        )
        other_result = await session.execute(other_stmt)
        for row in other_result.all():
            faculty_ids.add(row.faculty_id)

    return {
        "faculty_ids": list(faculty_ids),
        "student_ids": list(student_ids),
        "board_ids": list(board_ids),
        "section_id": slot.section_id,
    }


def _build_event(
    slot: TimetableSlot, action: EventAction, override_date: str | None, new_faculty_id: str | None
) -> dict:
    """Build the standardized timetable event payload."""
    event = {
        "type": "FACULTY_REASSIGNED" if action == "reassigned" else "SCHEDULE_UPDATED",
        "action": action,
        "slot_id": str(slot.id),
        "course_code": slot.course_code,
        "section_id": slot.section_id,
        "room_id": slot.room_id or "",
        "day_of_week": slot.day_of_week,
        "start_time": str(slot.start_time) if slot.start_time else "",
        "end_time": str(slot.end_time) if slot.end_time else "",
        "faculty_id": slot.faculty_id,
        "slot_type": slot.slot_type,
        "timestamp": datetime.now(UTC).isoformat(),
    }

    if override_date:
        event["override_date"] = override_date
    if new_faculty_id:
        event["new_faculty_id"] = new_faculty_id

    return event


async def _dispatch(event: dict, targets: dict) -> None:
    """Send WS events to all affected rooms."""
    from app.services.system.websocket_manager import manager

    payload = json.dumps(event)

    for fid in targets["faculty_ids"]:
        await manager.broadcast_to_faculty(fid, payload)
        logger.info(
            "SCHEDULE_EVENT → faculty:%s  action=%s  slot=%s",
            fid,
            event["action"],
            event["slot_id"],
        )

    for bid in targets["board_ids"]:
        await manager.broadcast_to_board(bid, payload)
        logger.info(
            "SCHEDULE_EVENT → board:%s  action=%s  slot=%s", bid, event["action"], event["slot_id"]
        )

    if targets.get("section_id"):
        await manager.broadcast_to_section(targets["section_id"], payload)
        logger.info(
            "SCHEDULE_EVENT → section:%s  action=%s  slot=%s",
            targets["section_id"],
            event["action"],
            event["slot_id"],
        )


async def _invalidate_caches(slot: TimetableSlot, targets: dict) -> None:
    """Invalidate hydration caches for affected users + board."""
    from app.services.common.cache_invalidator import invalidate_timetable_slot
    from app.services.notification_service import NotificationService

    all_users = list(set(targets["faculty_ids"] + targets["student_ids"]))
    if all_users:
        await NotificationService.broadcast_invalidation(
            user_ids=all_users,
            action="INVALIDATE_LOCAL_DB",
            target="timetable",
        )

    await invalidate_timetable_slot(slot.id)
