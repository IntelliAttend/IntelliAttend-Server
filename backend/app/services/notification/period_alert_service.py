import asyncio
import logging
from datetime import date, datetime, time, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.enrollment import TimetableSlot
from app.services.system.broadcast_helper import build_notification_payload
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)

ALERT_WINDOWS_MINUTES: list[int] = [10, 5, 1]
SCAN_INTERVAL_SECONDS: int = 60
DEDUP_TTL_SECONDS: int = 86400


class PeriodAlertService:

    @staticmethod
    async def _get_redis() -> Any:
        from app.core.redis import redis_client
        return redis_client

    @staticmethod
    async def run_periodic_check() -> None:
        logger.info("PeriodAlertService: periodic check started (every %ds)", SCAN_INTERVAL_SECONDS)
        while True:
            try:
                await PeriodAlertService._scan_upcoming_periods()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error("PeriodAlertService: scan error: %s", e)
            await asyncio.sleep(SCAN_INTERVAL_SECONDS)

    @staticmethod
    async def _scan_upcoming_periods() -> None:
        today = date.today()
        day_of_week = today.weekday()
        now = datetime.now(timezone.utc)

        now_time = now.time().replace(microsecond=0)

        if day_of_week >= 5:
            return

        factory = get_session_factory()
        async with factory() as session:
            stmt = select(TimetableSlot).where(
                TimetableSlot.day_of_week == day_of_week,
            )
            result = await session.execute(stmt)
            slots = list(result.scalars().all())

        if not slots:
            return

        redis_client = await PeriodAlertService._get_redis()

        for slot in slots:
            if not slot.start_time:
                continue

            diff_minutes = PeriodAlertService._minutes_until(slot.start_time, now_time)
            if diff_minutes is None:
                continue

            for window in ALERT_WINDOWS_MINUTES:
                if diff_minutes != window:
                    continue

                dedup_key = f"period_alert:{slot.faculty_id}:{slot.id}:{today.isoformat()}:{window}min"

                if redis_client:
                    already_sent = await redis_client.get(dedup_key)
                    if already_sent:
                        continue

                await PeriodAlertService._send_alert(slot, window)

                if redis_client:
                    await redis_client.set(dedup_key, "1", ex=DEDUP_TTL_SECONDS)

    @staticmethod
    def _minutes_until(slot_start: time, current_time: time) -> int | None:
        slot_minutes = slot_start.hour * 60 + slot_start.minute
        current_minutes = current_time.hour * 60 + current_time.minute
        diff = slot_minutes - current_minutes
        if diff < 0:
            return None
        return diff

    @staticmethod
    async def _get_faculty_institution_id(faculty_id: str) -> str:
        try:
            from app.models.user import User
            factory = get_session_factory()
            async with factory() as session:
                result = await session.execute(
                    select(User.institution_id).where(User.id == faculty_id)
                )
                inst = result.scalar_one_or_none()
                return inst or ""
        except Exception:
            return ""

    @staticmethod
    async def _send_alert(slot: TimetableSlot, window_minutes: int) -> None:
        course_code = slot.course_code or "Unknown"
        section_id = slot.section_id or "Unknown"
        room_id = slot.room_id or "Unknown"
        institution_id = await PeriodAlertService._get_faculty_institution_id(slot.faculty_id)

        title = "Period Starting Soon"
        body = f"{course_code} · Section {section_id} · Room {room_id} · Starts in {window_minutes} min"

        payload = build_notification_payload(
            event_id=str(uuid4()),
            notification_id=str(uuid4()),
            institution_id=institution_id,
            version=1,
            priority="P2",
            notification_type="academic",
            title=title,
            body=body,
            requires_acknowledgement=False,
            data={
                "timetable_slot_id": str(slot.id),
                "course_code": course_code,
                "section_id": section_id,
                "room_id": room_id,
                "starts_in_minutes": window_minutes,
                "alert_window": f"{window_minutes}min",
                "faculty_id": slot.faculty_id,
            },
        )

        try:
            await manager.broadcast_to_faculty(slot.faculty_id, payload)
            logger.info(
                "Period alert sent to faculty=%s for slot=%s (%d min)",
                slot.faculty_id[:12], slot.id, window_minutes,
            )
        except Exception as e:
            logger.warning(
                "Failed to send period alert to faculty=%s: %s",
                slot.faculty_id[:12], e,
            )
