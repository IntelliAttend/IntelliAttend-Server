import asyncio
import logging
from datetime import date, time
from functools import partial
from typing import Any
from uuid import uuid4

from firebase_admin import messaging
from firebase_admin.exceptions import FirebaseError
from sqlalchemy import select

from app.core.config import settings
from app.core.database import get_session_factory
from app.core.redis import tenant_key
from app.core.tenancy.repository import scope_select
from app.core.timekernel import CalendarResolver, Clock, context_clock
from app.models.attendance_session import AttendanceSession
from app.models.enrollment import TimetableOverride, TimetableSlot
from app.models.faculty_period_alert import FacultyPeriodAlert
from app.models.institution import Institution
from app.models.user import User
from app.services.system.broadcast_helper import build_notification_payload
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)

ALERT_WINDOWS_MINUTES: list[int] = [10, 5, 3, 1]
LATE_START_MINUTES: int = 3
OVERDUE_START_MINUTES: int = 10
SCAN_INTERVAL_SECONDS: int = 60
DEDUP_TTL_SECONDS: int = 43200


class PeriodAlertService:
    @staticmethod
    async def _get_redis() -> Any:
        from app.core.redis import redis_client

        return redis_client

    @staticmethod
    async def run_periodic_check() -> None:
        logger.info(
            "[FacultyPeriodAlert] periodic check started (every %ds)", SCAN_INTERVAL_SECONDS
        )
        while True:
            try:
                await PeriodAlertService._scan_all_tenants(
                    PeriodAlertService._scan_upcoming_periods
                )
                await PeriodAlertService._scan_all_tenants(
                    PeriodAlertService._scan_late_starting_periods
                )
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error("[FacultyPeriodAlert] scan error: %s", e, exc_info=True)
            await asyncio.sleep(SCAN_INTERVAL_SECONDS)

    @staticmethod
    async def _active_tenants() -> list[tuple[str, str]]:
        """Every active campus, with its own timezone."""
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.institution import Institution

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Institution.id, Institution.timezone).where(
                        Institution.status == "active"
                    )
                )
            ).all()
        return [(str(r[0]), r[1] or settings.TIMEZONE) for r in rows]

    @staticmethod
    async def _tenant_clocks() -> list[tuple[str, Clock]]:
        """One clock per active tenant, from its IANA timezone.

        Kept alongside the tenant-context scan so background callers and tests
        can inject a fixed clock without weakening tenant scoping.
        """
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Institution.id, Institution.timezone).where(
                        Institution.status == "active"
                    )
                )
            ).all()
        clocks: list[tuple[str, Clock]] = []
        for institution_id, timezone_name in rows:
            try:
                clocks.append((str(institution_id), Clock(timezone_name or settings.TIMEZONE)))
            except ValueError as exc:
                logger.warning(
                    "[FacultyPeriodAlert] skipping tenant %s: %s", institution_id, exc
                )
        return clocks

    @staticmethod
    async def _scan_all_tenants(scan) -> None:
        """Run a scan once per campus, in that campus's own time.

        A background job spans every tenant, so it must not use the
        server's clock and must not read every campus's rows at once. The
        previous version scanned all TimetableSlot rows with the server's
        local date and UTC time, which both mis-fired across timezones and
        leaked one campus's schedule into another's alerts.
        """
        from app.core.tenancy.context import (
            TenantContext,
            clear_tenant_context,
            set_tenant_context,
        )

        for institution_id, tenant_tz in await PeriodAlertService._active_tenants():
            set_tenant_context(
                TenantContext(tenant_id=institution_id, timezone=tenant_tz)
            )
            try:
                await scan(institution_id)
            except Exception:
                logger.exception(
                    "[FacultyPeriodAlert] tenant scan failed for %s", institution_id
                )
            finally:
                clear_tenant_context()

    @staticmethod
    async def _scan_upcoming_periods(
        institution_id: str | None = None, clock: Clock | None = None
    ) -> None:
        if institution_id is None:
            from app.core.tenancy.context import (
                TenantContext,
                clear_tenant_context,
                set_tenant_context,
            )

            for tenant_id, tenant_clock in await PeriodAlertService._tenant_clocks():
                set_tenant_context(
                    TenantContext(
                        tenant_id=tenant_id, timezone=tenant_clock.timezone_name
                    )
                )
                try:
                    await PeriodAlertService._scan_upcoming_periods(tenant_id, tenant_clock)
                finally:
                    clear_tenant_context()
            return

        # One clock for the whole scan. A caller may inject a fixed clock;
        # otherwise context_clock() reads this tenant's timezone and the
        # shared utc_now() default, so a frozen test clock controls both.
        active_clock = clock or context_clock()
        today = active_clock.today()
        now_time = active_clock.now_local().time().replace(microsecond=0)
        now_minutes = now_time.hour * 60 + now_time.minute

        factory = get_session_factory()
        async with factory() as session:
            # Server-resolved day state: weekly off, holiday, exam and
            # follows_day substitution all come from the calendar engine.
            eff_day = await CalendarResolver(session).effective_day(institution_id, today)
            if not eff_day.is_teaching_day:
                return
            if (
                eff_day.teaching_window_start is not None
                and now_minutes < eff_day.teaching_window_start
            ):
                return
            if (
                eff_day.teaching_window_end is not None
                and now_minutes > eff_day.teaching_window_end
            ):
                return
            stmt = scope_select(select(TimetableSlot), TimetableSlot).where(
                TimetableSlot.day_of_week == eff_day.timetable_weekday,
                TimetableSlot.institution_id == institution_id,
            )
            result = await session.execute(stmt)
            slots = list(result.scalars().all())

        if not slots:
            return

        overrides = await PeriodAlertService._fetch_today_overrides(today)
        redis_client = await PeriodAlertService._get_redis()

        for slot in slots:
            if not slot.start_time:
                continue

            diff_minutes = PeriodAlertService._minutes_until(slot.start_time, now_time)
            if diff_minutes is None:
                continue

            effective_faculty, _ = await PeriodAlertService._resolve_effective_faculty(
                slot, overrides
            )

            for window in ALERT_WINDOWS_MINUTES:
                if diff_minutes != window:
                    continue

                dedup_key = (
                    f"{tenant_key('period_alert')}:{effective_faculty}:{slot.id}:{today.isoformat()}:{window}min"
                )

                if redis_client:
                    already_sent = await redis_client.get(dedup_key)
                    if already_sent:
                        continue


                if window == 3:
                    await PeriodAlertService._send_reminder(
                        slot, institution_id, window, effective_faculty
                    )
                else:
                    await PeriodAlertService._send_alert(
                        slot, institution_id, window, effective_faculty
                    )

                if redis_client:
                    await redis_client.set(dedup_key, "1", ex=DEDUP_TTL_SECONDS)

    @staticmethod
    async def _scan_late_starting_periods(
        institution_id: str | None = None, clock: Clock | None = None
    ) -> None:
        if institution_id is None:
            from app.core.tenancy.context import (
                TenantContext,
                clear_tenant_context,
                set_tenant_context,
            )

            for tenant_id, tenant_clock in await PeriodAlertService._tenant_clocks():
                set_tenant_context(
                    TenantContext(
                        tenant_id=tenant_id, timezone=tenant_clock.timezone_name
                    )
                )
                try:
                    await PeriodAlertService._scan_late_starting_periods(
                        tenant_id, tenant_clock
                    )
                finally:
                    clear_tenant_context()
            return

        # One clock for the whole scan. A caller may inject a fixed clock;
        # otherwise context_clock() reads this tenant's timezone and the
        # shared utc_now() default, so a frozen test clock controls both.
        active_clock = clock or context_clock()
        today = active_clock.today()
        now_time = active_clock.now_local().time().replace(microsecond=0)
        now_minutes = now_time.hour * 60 + now_time.minute

        factory = get_session_factory()
        async with factory() as session:
            # Server-resolved day state: weekly off, holiday, exam and
            # follows_day substitution all come from the calendar engine.
            eff_day = await CalendarResolver(session).effective_day(institution_id, today)
            if not eff_day.is_teaching_day:
                return
            if (
                eff_day.teaching_window_start is not None
                and now_minutes < eff_day.teaching_window_start
            ):
                return
            if (
                eff_day.teaching_window_end is not None
                and now_minutes > eff_day.teaching_window_end
            ):
                return
            stmt = scope_select(select(TimetableSlot), TimetableSlot).where(
                TimetableSlot.day_of_week == eff_day.timetable_weekday,
                TimetableSlot.institution_id == institution_id,
            )
            result = await session.execute(stmt)
            slots = list(result.scalars().all())

        if not slots:
            return

        overrides = await PeriodAlertService._fetch_today_overrides(today)
        redis_client = await PeriodAlertService._get_redis()

        for slot in slots:
            if not slot.start_time:
                continue

            minutes_since = PeriodAlertService._minutes_since(slot.start_time, now_time)
            if minutes_since is None:
                continue

            effective_faculty, _ = await PeriodAlertService._resolve_effective_faculty(
                slot, overrides
            )

            # Check if any session exists for this slot
            async with factory() as db_session:
                session_stmt = scope_select(select(AttendanceSession), AttendanceSession).where(
                    AttendanceSession.slot_id == slot.id,
                    AttendanceSession.status.in_(["igniting", "active", "closed"]),
                )
                session_result = await db_session.execute(session_stmt)
                existing_session = session_result.scalar_one_or_none()

            if existing_session:
                continue

            if minutes_since == LATE_START_MINUTES:
                dedup_key = f"{tenant_key('period_alert:late')}:{effective_faculty}:{slot.id}:{today.isoformat()}:{LATE_START_MINUTES}min"
                if redis_client:
                    already_sent = await redis_client.get(dedup_key)
                    if already_sent:
                        continue

                await PeriodAlertService._send_late_start_alert(
                    slot, institution_id, effective_faculty
                )

                if redis_client:
                    await redis_client.set(dedup_key, "1", ex=DEDUP_TTL_SECONDS)

            elif minutes_since == OVERDUE_START_MINUTES:
                dedup_key = f"{tenant_key('period_alert:overdue')}:{effective_faculty}:{slot.id}:{today.isoformat()}:{OVERDUE_START_MINUTES}min"
                if redis_client:
                    already_sent = await redis_client.get(dedup_key)
                    if already_sent:
                        continue


                # Send escalation to the faculty
                await PeriodAlertService._send_overdue_start_alert(
                    slot, institution_id, effective_faculty
                )

                # Send admin escalation
                await PeriodAlertService._send_admin_escalation(
                    slot, institution_id, effective_faculty
                )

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
    def _minutes_since(slot_start: time, current_time: time) -> int | None:
        slot_minutes = slot_start.hour * 60 + slot_start.minute
        current_minutes = current_time.hour * 60 + current_time.minute
        diff = current_minutes - slot_minutes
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
                    scope_select(select(User.institution_id), User).where(User.id == faculty_id)
                )
                inst = result.scalar_one_or_none()
                return inst or ""
        except Exception as e:
            logger.warning(
                "[FacultyPeriodAlert] failed to resolve institution for faculty=%s: %s",
                faculty_id[:12],
                e,
            )
            return ""

    @staticmethod
    async def _resolve_effective_faculty(
        slot: TimetableSlot, overrides: dict[int, str]
    ) -> tuple[str, str]:
        effective_faculty = overrides.get(slot.id, slot.faculty_id)
        effective_room = ""  # room override not critical for alerts
        return effective_faculty, effective_room

    @staticmethod
    async def _fetch_today_overrides(today: date) -> dict[int, str]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(TimetableOverride), TimetableOverride).where(TimetableOverride.date == today)
            result = await session.execute(stmt)
            rows = result.scalars().all()
            return {row.slot_id: row.faculty_id for row in rows}

    @staticmethod
    async def _get_institution_admins(institution_id: str) -> list[str]:
        if not institution_id:
            return []
        try:
            factory = get_session_factory()
            async with factory() as session:
                stmt = scope_select(select(User.id), User).where(
                    User.institution_id == institution_id,
                    User.role.in_(["admin", "super_admin"]),
                    User.is_active.is_(True),
                )
                result = await session.execute(stmt)
                return [row[0] for row in result.all()]
        except Exception as e:
            logger.warning(
                "[FacultyPeriodAlert] failed to fetch admins for institution=%s: %s",
                institution_id[:12] if institution_id else "",
                e,
            )
            return []

    @staticmethod
    async def _send_fcm_to_user(
        user_id: str, title: str, body: str, data: dict | None = None
    ) -> None:
        from app.models.device_token import DeviceToken

        try:
            factory = get_session_factory()
            async with factory() as session:
                stmt = scope_select(select(DeviceToken), DeviceToken).where(
                    DeviceToken.user_id == user_id,
                    DeviceToken.active.is_(True),
                )
                result = await session.execute(stmt)
                devices = list(result.scalars().all())
            if not devices:
                return
            loop = asyncio.get_running_loop()
            for device in devices:
                message = messaging.Message(
                    notification=messaging.Notification(title=title, body=body),
                    data=data or {},
                    token=device.token,
                )
                try:
                    await loop.run_in_executor(None, partial(messaging.send, message))
                except FirebaseError as e:
                    if e.code in ("UNREGISTERED", "INVALID_ARGUMENT"):
                        async with factory() as session:
                            from sqlalchemy import update

                            update_stmt = (
                                update(DeviceToken)
                                .where(DeviceToken.token == device.token)
                                .values(active=False)
                            )
                            await session.execute(update_stmt)
                            await session.commit()
                    else:
                        logger.warning("FCM failed for user=%s: %s", user_id[:12], e)
        except Exception as e:
            logger.warning(
                "[FacultyPeriodAlert] FCM send error for user=%s: %s",
                user_id[:12] if user_id else "",
                e,
            )

    @staticmethod
    async def _persist_alert(
        slot: TimetableSlot | None,
        institution_id: str,
        alert_type: str,
        trigger_minutes: int,
        delivery_status: str,
        error_message: str | None,
        session_exists: bool | None,
        context_data: dict | None,
        target_faculty_id: str | None = None,
    ) -> None:
        try:
            factory = get_session_factory()
            async with factory() as db_session:
                record = FacultyPeriodAlert(
                    id=str(uuid4()),
                    timetable_slot_id=slot.id if slot else 0,
                    faculty_id=target_faculty_id or (slot.faculty_id if slot else "unknown"),
                    institution_id=institution_id,
                    course_code=(
                        slot.course_code
                        if slot
                        else (context_data or {}).get("course_code", "Unknown")
                    )
                    or "Unknown",
                    section_id=(
                        slot.section_id
                        if slot
                        else (context_data or {}).get("section_id", "Unknown")
                    )
                    or "Unknown",
                    room_id=(slot.room_id if slot else (context_data or {}).get("room_id", ""))
                    or "",
                    alert_type=alert_type,
                    trigger_minutes=trigger_minutes,
                    sent_at=context_clock().now_utc(),
                    delivery_status=delivery_status,
                    error_message=error_message,
                    session_exists=session_exists,
                    context_data=context_data,
                    created_at=context_clock().now_utc(),
                )
                db_session.add(record)
                await db_session.commit()
        except Exception as e:
            logger.error(
                "[FacultyPeriodAlert] failed to persist alert record type=%s slot=%s faculty=%s: %s",
                alert_type,
                getattr(slot, "id", "N/A"),
                target_faculty_id[:12] if target_faculty_id else "N/A",
                e,
                exc_info=True,
            )

    @staticmethod
    async def _resolve_slot_details(slot_id: int) -> dict | None:
        try:
            factory = get_session_factory()
            async with factory() as session:
                from app.models.department import Course

                stmt = (
                    scope_select(select(
                        TimetableSlot.course_code,
                        TimetableSlot.section_id,
                        TimetableSlot.room_id,
                        TimetableSlot.start_time,
                        TimetableSlot.end_time,
                        Course.name.label("course_name"),
                    ), TimetableSlot)
                    .join(Course, TimetableSlot.course_code == Course.code)
                    .where(TimetableSlot.id == slot_id)
                )
                result = await session.execute(stmt)
                row = result.one_or_none()
                if row:
                    return {
                        "course_code": row.course_code,
                        "course_name": row.course_name,
                        "section_id": row.section_id,
                        "room_id": row.room_id or "",
                        "start_time": row.start_time.strftime("%H:%M") if row.start_time else "",
                        "end_time": row.end_time.strftime("%H:%M") if row.end_time else "",
                    }
                return None
        except Exception as e:
            logger.warning(
                "[FacultyPeriodAlert] failed to resolve slot details for slot=%s: %s", slot_id, e
            )
            return None

    @staticmethod
    async def _send_assigned_notification(slot_id: int, faculty_id: str, date_str: str) -> None:
        details = await PeriodAlertService._resolve_slot_details(slot_id)
        if not details:
            return

        institution_id = await PeriodAlertService._get_faculty_institution_id(faculty_id)
        course_display = details["course_name"] or details["course_code"]

        title = "New Class Assignment Today"
        body = (
            f"You have been assigned for {course_display} "
            f"(Section {details['section_id']}) at {details['start_time']}–{details['end_time']} "
            f"in Room {details['room_id']} on {date_str}."
        )

        payload = build_notification_payload(
            event_id=str(uuid4()),
            notification_id=str(uuid4()),
            institution_id=institution_id,
            version=1,
            priority="P1",
            notification_type="academic",
            title=title,
            body=body,
            requires_acknowledgement=False,
            data={
                "timetable_slot_id": str(slot_id),
                "course_code": details["course_code"],
                "section_id": details["section_id"],
                "room_id": details["room_id"],
                "start_time": details["start_time"],
                "end_time": details["end_time"],
                "override_date": date_str,
                "alert_type": "assigned_alert",
                "faculty_id": faculty_id,
            },
        )

        try:
            await manager.broadcast_to_faculty(faculty_id, payload)
            await PeriodAlertService._send_fcm_to_user(faculty_id, title, body)
            logger.info(
                "[FacultyPeriodAlert] type=assigned_alert faculty=%s slot=%s date=%s status=sent",
                faculty_id[:12],
                slot_id,
                date_str,
            )
            delivery_status = "sent"
            error_message = None
        except Exception as e:
            delivery_status = "failed"
            error_message = str(e)
            logger.warning(
                "[FacultyPeriodAlert] type=assigned_alert faculty=%s slot=%s date=%s status=failed error=%s",
                faculty_id[:12],
                slot_id,
                date_str,
                e,
            )

        await PeriodAlertService._persist_alert(
            slot=None,
            institution_id=institution_id,
            alert_type="assigned_alert",
            trigger_minutes=0,
            delivery_status=delivery_status,
            error_message=error_message,
            session_exists=None,
            context_data={
                "override_date": date_str,
                "alert_category": "assignment",
                "course_code": details["course_code"],
                "section_id": details["section_id"],
            },
            target_faculty_id=faculty_id,
        )

    @staticmethod
    async def _send_reassigned_notification(
        slot_id: int, original_faculty_id: str, new_faculty_id: str, date_str: str
    ) -> None:
        details = await PeriodAlertService._resolve_slot_details(slot_id)
        if not details:
            return

        institution_id = await PeriodAlertService._get_faculty_institution_id(original_faculty_id)
        course_display = details["course_name"] or details["course_code"]

        title = "Class Reassigned"
        body = (
            f"Your class {course_display} (Section {details['section_id']}) "
            f"at {details['start_time']} today has been reassigned to another faculty."
        )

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
                "timetable_slot_id": str(slot_id),
                "course_code": details["course_code"],
                "section_id": details["section_id"],
                "override_date": date_str,
                "alert_type": "reassigned_alert",
                "original_faculty_id": original_faculty_id,
                "new_faculty_id": new_faculty_id,
            },
        )

        try:
            await manager.broadcast_to_faculty(original_faculty_id, payload)
            await PeriodAlertService._send_fcm_to_user(original_faculty_id, title, body)
            logger.info(
                "[FacultyPeriodAlert] type=reassigned_alert original_faculty=%s slot=%s date=%s status=sent",
                original_faculty_id[:12],
                slot_id,
                date_str,
            )
            delivery_status = "sent"
            error_message = None
        except Exception as e:
            delivery_status = "failed"
            error_message = str(e)
            logger.warning(
                "[FacultyPeriodAlert] type=reassigned_alert original_faculty=%s slot=%s date=%s status=failed error=%s",
                original_faculty_id[:12],
                slot_id,
                date_str,
                e,
            )

        await PeriodAlertService._persist_alert(
            slot=None,
            institution_id=institution_id,
            alert_type="assigned_alert",
            trigger_minutes=0,
            delivery_status=delivery_status,
            error_message=error_message,
            session_exists=None,
            context_data={
                "override_date": date_str,
                "alert_category": "reassignment",
                "original_faculty_id": original_faculty_id,
                "new_faculty_id": new_faculty_id,
            },
            target_faculty_id=original_faculty_id,
        )

    @staticmethod
    async def _send_alert(
        slot: TimetableSlot,
        institution_id: str,
        window_minutes: int,
        effective_faculty: str | None = None,
    ) -> None:
        faculty_id = effective_faculty or slot.faculty_id
        course_code = slot.course_code or "Unknown"
        section_id = slot.section_id or "Unknown"
        room_id = slot.room_id or "Unknown"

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
                "faculty_id": faculty_id,
            },
        )

        delivery_status = "sent"
        error_message = None
        try:
            await manager.broadcast_to_faculty(faculty_id, payload)
            await PeriodAlertService._send_fcm_to_user(faculty_id, title, body)
            logger.info(
                "[FacultyPeriodAlert] type=pre_class_reminder faculty=%s slot=%s course=%s window=%dmin status=sent",
                faculty_id[:12],
                slot.id,
                course_code,
                window_minutes,
            )
        except Exception as e:
            delivery_status = "failed"
            error_message = str(e)
            logger.warning(
                "[FacultyPeriodAlert] type=pre_class_reminder faculty=%s slot=%s course=%s window=%dmin status=failed error=%s",
                faculty_id[:12],
                slot.id,
                course_code,
                window_minutes,
                e,
            )

        await PeriodAlertService._persist_alert(
            slot=slot,
            institution_id=institution_id,
            alert_type="pre_class_reminder",
            trigger_minutes=-window_minutes,
            delivery_status=delivery_status,
            error_message=error_message,
            session_exists=None,
            context_data={
                "window_minutes": window_minutes,
                "alert_category": "pre_class",
                "starts_in_minutes": window_minutes,
            },
            target_faculty_id=faculty_id,
        )

    @staticmethod
    async def _send_reminder(
        slot: TimetableSlot,
        institution_id: str,
        window_minutes: int,
        effective_faculty: str | None = None,
    ) -> None:
        faculty_id = effective_faculty or slot.faculty_id
        course_code = slot.course_code or "Unknown"
        section_id = slot.section_id or "Unknown"
        room_id = slot.room_id or "Unknown"

        title = "Class Starting Soon — Please Get Ready"
        body = f"Your class {course_code} (Section {section_id}, Room {room_id}) starts in {window_minutes} minutes. Please be prepared to begin on time."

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
                "alert_type": "pre_class_reminder",
                "faculty_id": faculty_id,
            },
        )

        delivery_status = "sent"
        error_message = None
        try:
            await manager.broadcast_to_faculty(faculty_id, payload)
            await PeriodAlertService._send_fcm_to_user(faculty_id, title, body)
            logger.info(
                "[FacultyPeriodAlert] type=pre_class_reminder faculty=%s slot=%s course=%s window=%dmin status=sent",
                faculty_id[:12],
                slot.id,
                course_code,
                window_minutes,
            )
        except Exception as e:
            delivery_status = "failed"
            error_message = str(e)
            logger.warning(
                "[FacultyPeriodAlert] type=pre_class_reminder faculty=%s slot=%s course=%s window=%dmin status=failed error=%s",
                faculty_id[:12],
                slot.id,
                course_code,
                window_minutes,
                e,
            )

        await PeriodAlertService._persist_alert(
            slot=slot,
            institution_id=institution_id,
            alert_type="pre_class_reminder",
            trigger_minutes=-window_minutes,
            delivery_status=delivery_status,
            error_message=error_message,
            session_exists=None,
            context_data={
                "window_minutes": window_minutes,
                "alert_category": "pre_class",
                "starts_in_minutes": window_minutes,
            },
            target_faculty_id=faculty_id,
        )

    @staticmethod
    async def _send_late_start_alert(
        slot: TimetableSlot, institution_id: str, effective_faculty: str | None = None
    ) -> None:
        faculty_id = effective_faculty or slot.faculty_id
        course_code = slot.course_code or "Unknown"
        section_id = slot.section_id or "Unknown"
        room_id = slot.room_id or "Unknown"

        title = "Class Not Started — Immediate Action Required"
        body = (
            f"Your class {course_code} (Section {section_id}, Room {room_id}) was scheduled to "
            f"start {LATE_START_MINUTES} minutes ago but has not begun yet. No OTP has been generated. "
            f"Please start the session immediately."
        )

        payload = build_notification_payload(
            event_id=str(uuid4()),
            notification_id=str(uuid4()),
            institution_id=institution_id,
            version=1,
            priority="P1",
            notification_type="academic",
            title=title,
            body=body,
            requires_acknowledgement=True,
            data={
                "timetable_slot_id": str(slot.id),
                "course_code": course_code,
                "section_id": section_id,
                "room_id": room_id,
                "late_minutes": LATE_START_MINUTES,
                "alert_type": "late_start_alert",
                "faculty_id": faculty_id,
            },
        )

        delivery_status = "sent"
        error_message = None
        try:
            await manager.broadcast_to_faculty(faculty_id, payload)
            await PeriodAlertService._send_fcm_to_user(faculty_id, title, body)
            logger.info(
                "[FacultyPeriodAlert] type=late_start_alert faculty=%s slot=%s course=%s late=%dmin status=sent",
                faculty_id[:12],
                slot.id,
                course_code,
                LATE_START_MINUTES,
            )
        except Exception as e:
            delivery_status = "failed"
            error_message = str(e)
            logger.warning(
                "[FacultyPeriodAlert] type=late_start_alert faculty=%s slot=%s course=%s late=%dmin status=failed error=%s",
                faculty_id[:12],
                slot.id,
                course_code,
                LATE_START_MINUTES,
                e,
            )

        await PeriodAlertService._persist_alert(
            slot=slot,
            institution_id=institution_id,
            alert_type="late_start_alert",
            trigger_minutes=LATE_START_MINUTES,
            delivery_status=delivery_status,
            error_message=error_message,
            session_exists=False,
            context_data={
                "late_minutes": LATE_START_MINUTES,
                "alert_category": "post_class",
                "no_otp_generated": True,
                "scheduled_start_time": str(slot.start_time) if slot.start_time else None,
            },
            target_faculty_id=faculty_id,
        )

    @staticmethod
    async def _send_overdue_start_alert(
        slot: TimetableSlot, institution_id: str, effective_faculty: str
    ) -> None:
        course_code = slot.course_code or "Unknown"
        section_id = slot.section_id or "Unknown"
        room_id = slot.room_id or "Unknown"

        title = "Class Overdue — Escalation"
        body = (
            f"Your class {course_code} (Section {section_id}, Room {room_id}) is now "
            f"{OVERDUE_START_MINUTES} minutes overdue. No session has been started. "
            f"This has been escalated to the administration. Please start immediately."
        )

        payload = build_notification_payload(
            event_id=str(uuid4()),
            notification_id=str(uuid4()),
            institution_id=institution_id,
            version=1,
            priority="P0",
            notification_type="academic",
            title=title,
            body=body,
            requires_acknowledgement=True,
            data={
                "timetable_slot_id": str(slot.id),
                "course_code": course_code,
                "section_id": section_id,
                "room_id": room_id,
                "overdue_minutes": OVERDUE_START_MINUTES,
                "alert_type": "overdue_start_alert",
                "faculty_id": effective_faculty,
            },
        )

        delivery_status = "sent"
        error_message = None
        try:
            await manager.broadcast_to_faculty(effective_faculty, payload)
            await PeriodAlertService._send_fcm_to_user(effective_faculty, title, body)
            logger.info(
                "[FacultyPeriodAlert] type=overdue_start_alert faculty=%s slot=%s course=%s overdue=%dmin status=sent",
                effective_faculty[:12],
                slot.id,
                course_code,
                OVERDUE_START_MINUTES,
            )
        except Exception as e:
            delivery_status = "failed"
            error_message = str(e)
            logger.warning(
                "[FacultyPeriodAlert] type=overdue_start_alert faculty=%s slot=%s course=%s overdue=%dmin status=failed error=%s",
                effective_faculty[:12],
                slot.id,
                course_code,
                OVERDUE_START_MINUTES,
                e,
            )

        await PeriodAlertService._persist_alert(
            slot=slot,
            institution_id=institution_id,
            alert_type="overdue_start_alert",
            trigger_minutes=OVERDUE_START_MINUTES,
            delivery_status=delivery_status,
            error_message=error_message,
            session_exists=False,
            context_data={
                "overdue_minutes": OVERDUE_START_MINUTES,
                "alert_category": "post_class",
                "no_otp_generated": True,
                "scheduled_start_time": str(slot.start_time) if slot.start_time else None,
            },
            target_faculty_id=effective_faculty,
        )

    @staticmethod
    async def _send_admin_escalation(
        slot: TimetableSlot, institution_id: str, effective_faculty: str
    ) -> None:
        if not institution_id:
            return
        course_code = slot.course_code or "Unknown"
        section_id = slot.section_id or "Unknown"
        room_id = slot.room_id or "Unknown"

        admin_ids = await PeriodAlertService._get_institution_admins(institution_id)
        if not admin_ids:
            return

        title = "Class Not Started — Admin Alert"
        body = (
            f"Faculty {effective_faculty[:12]} has not started {course_code} (Section {section_id}, "
            f"Room {room_id}). The class is {OVERDUE_START_MINUTES} minutes overdue. "
            f"Please take necessary action."
        )

        payload = build_notification_payload(
            event_id=str(uuid4()),
            notification_id=str(uuid4()),
            institution_id=institution_id,
            version=1,
            priority="P0",
            notification_type="academic",
            title=title,
            body=body,
            requires_acknowledgement=True,
            data={
                "timetable_slot_id": str(slot.id),
                "course_code": course_code,
                "section_id": section_id,
                "room_id": room_id,
                "overdue_minutes": OVERDUE_START_MINUTES,
                "alert_type": "admin_escalation",
                "faculty_id": effective_faculty,
            },
        )

        for admin_id in admin_ids:
            delivery_status = "sent"
            error_message = None
            try:
                await manager.broadcast_to_user(admin_id, payload)
                await PeriodAlertService._send_fcm_to_user(admin_id, title, body)
                logger.info(
                    "[FacultyPeriodAlert] type=admin_escalation admin=%s slot=%s course=%s status=sent",
                    admin_id[:12],
                    slot.id,
                    course_code,
                )
            except Exception as e:
                delivery_status = "failed"
                error_message = str(e)
                logger.warning(
                    "[FacultyPeriodAlert] type=admin_escalation admin=%s slot=%s course=%s status=failed error=%s",
                    admin_id[:12],
                    slot.id,
                    course_code,
                    e,
                )

            await PeriodAlertService._persist_alert(
                slot=slot,
                institution_id=institution_id,
                alert_type="admin_escalation",
                trigger_minutes=OVERDUE_START_MINUTES,
                delivery_status=delivery_status,
                error_message=error_message,
                session_exists=False,
                context_data={
                    "overdue_minutes": OVERDUE_START_MINUTES,
                    "alert_category": "admin_escalation",
                    "no_otp_generated": True,
                    "scheduled_start_time": str(slot.start_time) if slot.start_time else None,
                    "assigned_faculty": effective_faculty[:12],
                },
                target_faculty_id=admin_id,
            )
