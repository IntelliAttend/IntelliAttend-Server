import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, select, text

from app.core.database import get_session_factory
from app.core.redis import redis_client as _redis_client
from app.core.tenancy.repository import scope_select
from app.models.board_profile import BoardProfile
from app.models.department import Room
from app.models.enrollment import TimetableSlot
from app.models.media_push import MediaPushSession
from app.models.user import User
from app.modules.media_push.schemas import MediaPushRequest, ScheduleConfig, TargetConfig

logger = logging.getLogger(__name__)


class MediaPushService:
    @staticmethod
    async def resolve_targets(config: TargetConfig) -> list[str]:
        """Resolve target_config to a list of board user IDs."""
        from app.core.tenancy.context import get_required_tenant

        campus_id = get_required_tenant().tenant_id
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(User.id, Room.building, Room.floor, Room.department_id), User)
                .join(BoardProfile, User.id == BoardProfile.user_id)
                .outerjoin(Room, BoardProfile.room_id == Room.id)
                .where(
                    User.role == "board",
                    User.deleted_at.is_(None),
                    BoardProfile.status == "active",
                )
            )
            conditions = []

            if config.board_ids:
                conditions.append(User.id.in_(config.board_ids))

            if config.building:
                conditions.append(Room.building == config.building)  # type: ignore[arg-type]

            if config.floor:
                conditions.append(Room.floor == config.floor)  # type: ignore[arg-type]

            if config.department:
                conditions.append(Room.department_id == config.department)  # type: ignore[arg-type]

            if config.section:
                stmt_joined = (
                    scope_select(select(User.id), User)
                    .join(BoardProfile, User.id == BoardProfile.user_id)
                    .outerjoin(Room, BoardProfile.room_id == Room.id)
                    .outerjoin(
                        TimetableSlot,
                        TimetableSlot.room_id == Room.id,
                    )
                    .where(
                        User.role == "board",
                        User.deleted_at.is_(None),
                        BoardProfile.status == "active",
                        TimetableSlot.section_id == config.section,
                    )
                    .distinct()
                )
                result = await session.execute(stmt_joined)
                section_board_ids = {row[0] for row in result.all()}
                if not section_board_ids:
                    return []
                conditions.append(User.id.in_(section_board_ids))

            if config.timetable_condition:
                now = datetime.now(UTC)
                today_dow = now.weekday()
                current_time = now.time()

                if config.timetable_condition == "on_break":
                    stmt_break = (
                        scope_select(select(User.id), User)
                        .join(BoardProfile, User.id == BoardProfile.user_id)
                        .outerjoin(Room, BoardProfile.room_id == Room.id)
                        .outerjoin(
                            TimetableSlot,
                            and_(
                                TimetableSlot.room_id == Room.id,
                                TimetableSlot.day_of_week == today_dow,
                            ),
                        )
                        .where(
                            User.role == "board",
                            User.deleted_at.is_(None),
                            BoardProfile.status == "active",
                        )
                        .distinct()
                    )
                    result = await session.execute(stmt_break)
                    all_board_ids = {row[0] for row in result.all()}

                    on_break_ids = set()
                    for bid in all_board_ids:
                        slot_stmt = scope_select(
                            select(
                                TimetableSlot.start_time,
                                TimetableSlot.end_time,
                            ),
                            TimetableSlot,
                        ).where(
                            TimetableSlot.room_id
                            == text(
                                "(SELECT bp.room_id FROM board_profiles bp "
                                "WHERE bp.user_id = :bid AND bp.institution_id = :campus)"
                            ),
                            TimetableSlot.day_of_week == today_dow,
                        )
                        slot_result = await session.execute(
                            slot_stmt.params(bid=bid, campus=campus_id)
                        )
                        slots = slot_result.all()

                        if not slots:
                            on_break_ids.add(bid)
                            continue

                        in_class = False
                        for start, end in slots:
                            if start <= current_time <= end:
                                in_class = True
                                break

                        if not in_class:
                            on_break_ids.add(bid)

                    if on_break_ids:
                        conditions.append(User.id.in_(on_break_ids))
                    else:
                        return []

                elif config.timetable_condition == "no_class":
                    stmt_no_class = (
                        scope_select(select(User.id), User)
                        .join(BoardProfile, User.id == BoardProfile.user_id)
                        .outerjoin(Room, BoardProfile.room_id == Room.id)
                        .outerjoin(
                            TimetableSlot,
                            and_(
                                TimetableSlot.room_id == Room.id,
                                TimetableSlot.day_of_week == today_dow,
                            ),
                        )
                        .where(
                            User.role == "board",
                            User.deleted_at.is_(None),
                            BoardProfile.status == "active",
                            TimetableSlot.id.is_(None),
                        )
                        .distinct()
                    )
                    result = await session.execute(stmt_no_class)
                    no_class_ids = {row[0] for row in result.all()}
                    if no_class_ids:
                        conditions.append(User.id.in_(no_class_ids))
                    else:
                        return []

                elif config.timetable_condition == "has_class_in_X_min":
                    minutes = config.timetable_minutes or 5
                    future_time = (
                        datetime.combine(datetime.now(tz=UTC).date(), current_time)
                        + timedelta(minutes=minutes)
                    ).time()

                    stmt_upcoming = (
                        scope_select(select(User.id), User)
                        .join(BoardProfile, User.id == BoardProfile.user_id)
                        .outerjoin(Room, BoardProfile.room_id == Room.id)
                        .outerjoin(
                            TimetableSlot,
                            and_(
                                TimetableSlot.room_id == Room.id,
                                TimetableSlot.day_of_week == today_dow,
                                TimetableSlot.start_time > current_time,
                                TimetableSlot.start_time <= future_time,
                            ),
                        )
                        .where(
                            User.role == "board",
                            User.deleted_at.is_(None),
                            BoardProfile.status == "active",
                            TimetableSlot.id.isnot(None),
                        )
                        .distinct()
                    )
                    result = await session.execute(stmt_upcoming)
                    upcoming_ids = {row[0] for row in result.all()}
                    if upcoming_ids:
                        conditions.append(User.id.in_(upcoming_ids))
                    else:
                        return []

            if conditions:
                stmt = stmt.where(and_(*conditions))

            result = await session.execute(stmt)
            board_ids = [row[0] for row in result.all()]
            return board_ids

    @staticmethod
    async def push_media(request: MediaPushRequest, admin_uid: str) -> dict[str, Any]:
        """Push media to targeted boards. Returns action result."""
        from app.services.system.broadcast_helper import build_media_push_payload
        from app.services.system.websocket_manager import manager

        session_id = str(uuid4())
        target_ids = await MediaPushService.resolve_targets(request.target_config)

        if not target_ids:
            return {
                "id": session_id,
                "title": request.title,
                "status": "no_targets",
                "targeted_count": 0,
                "ws_delivered_count": 0,
                "rest_fallback_count": 0,
            }

        factory = get_session_factory()
        now = datetime.now(UTC)

        schedule_config = None
        status = "active"
        next_fire_at = None
        if request.schedule:
            schedule_config = request.schedule.model_dump()
            status = "scheduled"
            next_fire_at = MediaPushService._compute_next_fire(request.schedule, now)

        async with factory() as session:
            media_session = MediaPushSession(
                id=session_id,
                title=request.title,
                media_url=request.media_url,
                media_type=request.media_type,
                display_duration_seconds=request.display_duration_seconds,
                target_config=request.target_config.model_dump(),
                schedule_config=schedule_config,
                status=status,
                created_by=admin_uid,
                next_fire_at=next_fire_at,
                started_at=now if status == "active" else None,
            )
            from app.core.tenancy.repository import stamp_instance

            # Fail closed: a media push without a tenant context must not be
            # written with a NULL institution_id and hidden by RLS.
            stamp_instance(media_session)
            session.add(media_session)
            await session.commit()

        if status == "scheduled":
            return {
                "id": session_id,
                "title": request.title,
                "status": "scheduled",
                "targeted_count": len(target_ids),
                "ws_delivered_count": 0,
                "rest_fallback_count": 0,
            }

        ws_delivered_count = 0
        ws_payload = build_media_push_payload(
            session_id=session_id,
            media_url=request.media_url,
            media_type=request.media_type,
            display_duration_seconds=request.display_duration_seconds,
        )

        for bid in target_ids:
            try:
                ws_result = await manager.broadcast_to_board(bid, ws_payload)
                ws_delivered = ws_result.get("subscriber_count", 0) > 0
                if not ws_delivered and _redis_client:
                    try:
                        ws_delivered = await _redis_client.exists(f"presence:board:{bid}")
                    except Exception:
                        pass
                if ws_delivered:
                    ws_delivered_count += 1
            except Exception as e:
                logger.warning("Failed to push media to board=%s: %s", bid, str(e)[:150])

        logger.info(
            "Media push %s sent to %d boards (ws=%d) by admin=%s",
            session_id[:8],
            len(target_ids),
            ws_delivered_count,
            admin_uid,
        )

        return {
            "id": session_id,
            "title": request.title,
            "status": "active",
            "targeted_count": len(target_ids),
            "ws_delivered_count": ws_delivered_count,
            "rest_fallback_count": len(target_ids) - ws_delivered_count,
        }

    @staticmethod
    async def clear_media(session_id: str) -> dict[str, Any]:
        """Clear media from all boards that received it."""
        from app.services.system.broadcast_helper import build_media_clear_payload
        from app.services.system.websocket_manager import manager

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(MediaPushSession), MediaPushSession).where(MediaPushSession.id == session_id)
            result = await session.execute(stmt)
            media_session = result.scalar_one_or_none()

            if not media_session:
                return {"error": "Session not found"}

            target_ids = await MediaPushService.resolve_targets(
                TargetConfig(**media_session.target_config)
            )

            media_session.status = "cleared"
            media_session.updated_at = datetime.now(UTC)
            await session.commit()

        ws_delivered_count = 0
        ws_payload = build_media_clear_payload(session_id=session_id)

        for bid in target_ids:
            try:
                ws_result = await manager.broadcast_to_board(bid, ws_payload)
                ws_delivered = ws_result.get("subscriber_count", 0) > 0
                if not ws_delivered and _redis_client:
                    try:
                        ws_delivered = await _redis_client.exists(f"presence:board:{bid}")
                    except Exception:
                        pass
                if ws_delivered:
                    ws_delivered_count += 1
            except Exception as e:
                logger.warning("Failed to clear media on board=%s: %s", bid, str(e)[:150])

        return {
            "id": session_id,
            "status": "cleared",
            "targeted_count": len(target_ids),
            "ws_delivered_count": ws_delivered_count,
        }

    @staticmethod
    async def get_active_pushes() -> list[dict[str, Any]]:
        """List all active media push sessions."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(MediaPushSession), MediaPushSession)
                .where(MediaPushSession.status == "active")
                .order_by(MediaPushSession.created_at.desc())
            )
            result = await session.execute(stmt)
            sessions = result.scalars().all()
            return [
                {
                    "id": s.id,
                    "title": s.title,
                    "media_url": s.media_url,
                    "media_type": s.media_type,
                    "status": s.status,
                    "display_duration_seconds": s.display_duration_seconds,
                    "target_config": s.target_config,
                    "created_by": s.created_by,
                    "started_at": s.started_at.isoformat() if s.started_at else None,
                    "expires_at": s.expires_at.isoformat() if s.expires_at else None,
                    "created_at": s.created_at.isoformat() if s.created_at else None,
                }
                for s in sessions
            ]

    @staticmethod
    async def get_schedules() -> list[dict[str, Any]]:
        """List all scheduled media push sessions."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(MediaPushSession), MediaPushSession)
                .where(MediaPushSession.status == "scheduled")
                .order_by(MediaPushSession.created_at.desc())
            )
            result = await session.execute(stmt)
            sessions = result.scalars().all()
            return [
                {
                    "id": s.id,
                    "title": s.title,
                    "media_url": s.media_url,
                    "media_type": s.media_type,
                    "status": s.status,
                    "schedule_config": s.schedule_config,
                    "next_fire_at": s.next_fire_at.isoformat() if s.next_fire_at else None,
                    "last_fired_at": s.last_fired_at.isoformat() if s.last_fired_at else None,
                    "created_at": s.created_at.isoformat() if s.created_at else None,
                }
                for s in sessions
            ]

    @staticmethod
    async def delete_session(session_id: str) -> bool:
        """Delete a media push session. Clears if active."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(MediaPushSession), MediaPushSession).where(MediaPushSession.id == session_id)
            result = await session.execute(stmt)
            media_session = result.scalar_one_or_none()
            if not media_session:
                return False

            if media_session.status == "active":
                await MediaPushService.clear_media(session_id)

            await session.delete(media_session)
            await session.commit()
            return True

    @staticmethod
    async def update_schedule(session_id: str, schedule: ScheduleConfig) -> dict[str, Any] | None:
        """Update a schedule's config and recompute next_fire_at."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(MediaPushSession), MediaPushSession).where(MediaPushSession.id == session_id)
            result = await session.execute(stmt)
            media_session = result.scalar_one_or_none()
            if not media_session:
                return None

            now = datetime.now(UTC)
            media_session.schedule_config = schedule.model_dump()
            media_session.next_fire_at = MediaPushService._compute_next_fire(schedule, now)
            media_session.updated_at = now
            await session.commit()

            return {
                "id": media_session.id,
                "title": media_session.title,
                "status": media_session.status,
                "schedule_config": media_session.schedule_config,
                "next_fire_at": media_session.next_fire_at.isoformat()
                if media_session.next_fire_at
                else None,
            }

    @staticmethod
    async def run_schedule_check() -> None:
        """Background loop: checks due scheduled pushes every 60 seconds."""
        logger.info("[MediaPushSchedule] schedule checker started (every 60s)")
        while True:
            try:
                await MediaPushService._check_schedules_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error("[MediaPushSchedule] check error: %s", e, exc_info=True)
            await asyncio.sleep(60)

    @staticmethod
    async def _check_schedules_once() -> None:
        """Fire due scheduled pushes."""
        factory = get_session_factory()
        now = datetime.now(UTC)

        from app.core.tenancy.context import system_context

        async with factory() as session:
            with system_context("media-push-scheduler"):
                # A cross-tenant scheduler: only the database policy limits it.
                stmt = select(MediaPushSession).where(
                    MediaPushSession.status == "scheduled",
                    MediaPushSession.next_fire_at.isnot(None),
                    MediaPushSession.next_fire_at <= now,
                )
                result = await session.execute(stmt)
                due_sessions = result.scalars().all()
                from app.core.tenancy.lifecycle_gate import live_tenant_ids

                live_ids = await live_tenant_ids(session)
                due_sessions = [
                    row
                    for row in due_sessions
                    if getattr(row, "institution_id", None) in live_ids
                ]

        for media_session in due_sessions:
            try:
                target_ids = await MediaPushService.resolve_targets(
                    TargetConfig(**media_session.target_config)
                )

                if target_ids:
                    from app.services.system.broadcast_helper import (
                        build_media_push_payload,
                    )
                    from app.services.system.websocket_manager import manager

                    ws_payload = build_media_push_payload(
                        session_id=media_session.id,
                        media_url=media_session.media_url,
                        media_type=media_session.media_type,
                        display_duration_seconds=media_session.display_duration_seconds,
                    )

                    for bid in target_ids:
                        try:
                            await manager.broadcast_to_board(bid, ws_payload)
                        except Exception as e:
                            logger.warning(
                                "Schedule fire failed for board=%s: %s",
                                bid,
                                str(e)[:100],
                            )

                async with factory() as session:
                    stmt = scope_select(select(MediaPushSession), MediaPushSession).where(MediaPushSession.id == media_session.id)
                    result = await session.execute(stmt)
                    sess = result.scalar_one()
                    sess.last_fired_at = now
                    sess.next_fire_at = MediaPushService._compute_next_fire(
                        ScheduleConfig(**sess.schedule_config), now
                    )
                    await session.commit()

                logger.info(
                    "Scheduled media push %s fired to %d boards",
                    media_session.id[:8],
                    len(target_ids),
                )
            except Exception as e:
                logger.error(
                    "Failed to fire scheduled media push %s: %s",
                    media_session.id[:8],
                    e,
                )

    @staticmethod
    def _compute_next_fire(schedule: ScheduleConfig, now: datetime) -> datetime:
        """Compute the next fire time for a schedule."""
        from datetime import date

        h, m = map(int, schedule.start_time.split(":"))
        start_date = date.fromisoformat(schedule.start_date) if schedule.start_date else now.date()
        end_date = date.fromisoformat(schedule.end_date) if schedule.end_date else None

        candidate = datetime.combine(start_date, datetime.min.time().replace(hour=h, minute=m))

        if candidate <= now.replace(tzinfo=None):
            candidate += timedelta(days=1)

        if end_date and candidate.date() > end_date:
            return now

        if schedule.recurrence == "weekdays":
            # Institution default: Monday-Saturday are working days; only
            # Sunday (weekday()==6) is the weekly holiday.
            while candidate.weekday() == 6:
                candidate += timedelta(days=1)
        elif schedule.recurrence == "weekly" and schedule.days_of_week:
            while candidate.weekday() not in schedule.days_of_week:
                candidate += timedelta(days=1)
        elif schedule.recurrence == "custom" and schedule.days_of_week:
            while candidate.weekday() not in schedule.days_of_week:
                candidate += timedelta(days=1)

        return candidate.replace(tzinfo=UTC)
