import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime, timezone
from functools import partial
from uuid import uuid4

from firebase_admin import messaging
from firebase_admin.exceptions import FirebaseError
from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.notification import StoredNotification
from app.models.notification_audience import NotificationAudience, NotificationAudienceMember
from app.models.notification_delivery import NotificationDelivery
from app.models.notification_master import NotificationMaster
from app.models.notification_metric import NotificationMetric
from app.models.user import User
from app.schemas.notification_schema import NotificationCreateRequest
from app.services.notification.dispatch_websocket import WebSocketDispatchService

logger = logging.getLogger(__name__)

DISPLAY_MODE_MAP: dict[str, str] = {
    "emergency": "full_screen",
    "alert": "overlay",
    "warning": "reminder",
    "system": "reminder",
    "broadcast": "overlay",
    "attendance": "default",
    "academic": "default",
    "placement": "default",
    "chat": "default",
}


class NotificationFanoutService:
    @staticmethod
    async def resolve_targets(
        institution_id: str,
        target_spec: dict,
    ) -> list[tuple[str, str]]:
        scope = target_spec.get("scope", "users")
        refs = target_spec.get("refs", [])

        factory = get_session_factory()
        async with factory() as session:
            if scope == "institution":
                stmt = scope_select(select(User.id, User.role), User).where(
                    User.institution_id == institution_id,
                    User.is_active.is_(True),
                )
                result = await session.execute(stmt)
                return list(result.all())

            if scope == "faculty":
                stmt = scope_select(select(User.id, User.role), User).where(
                    User.institution_id == institution_id,
                    User.role == "faculty",
                    User.is_active.is_(True),
                )
                result = await session.execute(stmt)
                return list(result.all())

            if scope == "students":
                stmt = scope_select(select(User.id, User.role), User).where(
                    User.institution_id == institution_id,
                    User.role == "student",
                    User.is_active.is_(True),
                )
                result = await session.execute(stmt)
                return list(result.all())

            if scope == "users":
                if not refs:
                    return []
                stmt = scope_select(select(User.id, User.role), User).where(
                    User.id.in_(refs),
                    User.institution_id == institution_id,
                    User.is_active.is_(True),
                )
                result = await session.execute(stmt)
                return list(result.all())

            if scope == "section":
                if not refs:
                    return []
                from app.models.enrollment import Enrollment

                stmt = (
                    scope_select(select(User.id, User.role), User)
                    .join(Enrollment, Enrollment.student_id == User.id)
                    .where(
                        Enrollment.section_id.in_(refs),
                        Enrollment.status == "active",
                        User.is_active.is_(True),
                    )
                )
                result = await session.execute(stmt)
                return list(result.all())

            if scope == "department":
                if not refs:
                    return []
                from app.models.department import Section
                from app.models.enrollment import Enrollment

                stmt = (
                    scope_select(select(User.id, User.role), User)
                    .join(Enrollment, Enrollment.student_id == User.id)
                    .join(Section, Section.id == Enrollment.section_id)
                    .where(
                        Section.department_id.in_(refs),
                        Enrollment.status == "active",
                        User.is_active.is_(True),
                    )
                )
                result = await session.execute(stmt)
                return list(result.all())

            return []

    @staticmethod
    def _compute_hash(user_ids: list[str]) -> str:
        sorted_ids = sorted(user_ids)
        raw = ",".join(sorted_ids)
        return hashlib.sha256(raw.encode()).hexdigest()

    @staticmethod
    async def create_and_dispatch(
        request: NotificationCreateRequest,
        created_by: str,
        institution_id: str,
    ) -> str:
        notif_id = str(uuid4())
        now = datetime.now(UTC)

        resolved = await NotificationFanoutService.resolve_targets(
            institution_id=institution_id,
            target_spec=request.target_spec,
        )

        user_ids = [uid for uid, _ in resolved]
        audience_hash = NotificationFanoutService._compute_hash(user_ids) if user_ids else None
        audience_count = len(user_ids)

        factory = get_session_factory()
        async with factory() as session:
            master = NotificationMaster(
                id=notif_id,
                institution_id=institution_id,
                version=1,
                source_type=request.source_type,
                notification_type=request.notification_type,
                priority=request.priority,
                severity=request.severity,
                status="DISPATCHING",
                title=request.title,
                body=request.body,
                target_spec=request.target_spec,
                audience_count=audience_count,
                audience_hash=audience_hash,
                requires_acknowledgement=request.requires_acknowledgement,
                created_by=created_by,
                created_at=now,
                updated_at=now,
                scheduled_at=request.scheduled_at,
                expires_at=request.expires_at,
            )
            session.add(master)
            await session.flush()

            audience = NotificationAudience(
                notification_id=notif_id,
                institution_id=institution_id,
                target_spec=request.target_spec,
                total_count=audience_count,
                snapshot_hash=audience_hash,
                snapshot_taken_at=now,
            )
            session.add(audience)

            if request.priority == "P1" and user_ids:
                for uid in user_ids:
                    session.add(
                        NotificationAudienceMember(
                            id=str(uuid4()),
                            notification_id=notif_id,
                            user_id=uid,
                            institution_id=institution_id,
                        )
                    )

            for uid, role in resolved:
                session.add(
                    StoredNotification(
                        id=str(uuid4()),
                        institution_id=institution_id,
                        user_id=uid,
                        notification_id=notif_id,
                        type=request.notification_type,
                        priority=request.priority,
                        notification_type=request.notification_type,
                        severity=request.severity,
                        requires_acknowledgement=request.requires_acknowledgement,
                        title=request.title,
                        body=request.body,
                        event_id=str(uuid4()),
                        created_at=now,
                    )
                )
                session.add(
                    NotificationDelivery(
                        id=str(uuid4()),
                        institution_id=institution_id,
                        notification_id=notif_id,
                        user_id=uid,
                        channels=["ws"],
                        ws_status="delivered",
                        fcm_status="pending",
                        board_status="pending",
                        created_at=now,
                    )
                )

            metric = NotificationMetric(
                notification_id=notif_id,
                institution_id=institution_id,
                sent_count=audience_count,
                ws_delivered=audience_count,
                updated_at=now,
            )
            session.add(metric)

            await session.commit()

        display_mode = request.display_mode or DISPLAY_MODE_MAP.get(
            request.notification_type, "default"
        )

        await WebSocketDispatchService.dispatch_to_users(
            user_ids=resolved,
            notification_id=notif_id,
            institution_id=institution_id,
            priority=request.priority,
            notification_type=request.notification_type,
            display_mode=display_mode,
            severity=request.severity,
            title=request.title,
            body=request.body,
            requires_acknowledgement=request.requires_acknowledgement,
            data=request.target_spec.get("data"),
        )

        # Send FCM push notifications (for screen-off / backgrounded devices).
        # The platform Communication allowance can switch the app channel
        # off per institution; stored + WebSocket delivery above still stand.
        _app_enabled = True
        try:
            from app.services.messaging_service import MessagingService

            async with factory() as _session:
                _eff = await MessagingService.effective_communication_settings(
                    _session, institution_id
                )
            _app_enabled = _eff["channels"].get("app", True)
        except Exception as _exc:  # allowance check must never block alerts
            logger.debug("Communication app-channel check skipped: %s", _exc)
        if _app_enabled:
            await NotificationFanoutService._send_fcm_pushes(
            user_ids=user_ids,
            notification_id=notif_id,
            title=request.title,
            body=request.body,
            priority=request.priority,
            notification_type=request.notification_type,
            requires_acknowledgement=request.requires_acknowledgement,
        )

        async with factory() as session:
            stmt = scope_select(select(NotificationMaster), NotificationMaster).where(NotificationMaster.id == notif_id)
            result = await session.execute(stmt)
            master = result.scalar_one()
            master.status = "ACTIVE"
            master.updated_at = datetime.now(UTC)
            await session.commit()

        logger.info(
            "Notification %s dispatched to %d users (priority=%s)",
            notif_id[:8],
            audience_count,
            request.priority,
        )
        return notif_id

    @staticmethod
    async def _send_fcm_pushes(
        user_ids: list[str],
        notification_id: str,
        title: str,
        body: str,
        priority: str,
        notification_type: str,
        requires_acknowledgement: bool,
    ) -> None:
        """Send FCM push notifications to all target users' devices."""
        if not user_ids:
            return

        from app.models.device_token import DeviceToken

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(DeviceToken), DeviceToken).where(
                DeviceToken.user_id.in_(user_ids),
                DeviceToken.active.is_(True),
            )
            result = await session.execute(stmt)
            devices = list(result.scalars().all())

        if not devices:
            logger.debug("No FCM-registered devices for %d users", len(user_ids))
            return

        loop = asyncio.get_running_loop()
        stale_tokens: list[str] = []
        sent_count = 0

        for device in devices:
            message = messaging.Message(
                notification=messaging.Notification(
                    title=title,
                    body=body,
                ),
                data={
                    "type": "NOTIFICATION",
                    "notification_id": notification_id,
                    "title": title,
                    "body": body,
                    "priority": priority,
                    "notification_type": notification_type,
                    "requires_acknowledgement": str(requires_acknowledgement).lower(),
                },
                token=device.token,
            )
            try:
                await loop.run_in_executor(None, partial(messaging.send, message))
                sent_count += 1
            except FirebaseError as e:
                if e.code in ("UNREGISTERED", "INVALID_ARGUMENT"):
                    stale_tokens.append(device.token)
                else:
                    logger.warning("FCM push failed for device %s: %s", device.id, e)

        if stale_tokens:
            async with factory() as session:
                from sqlalchemy import update

                stmt = (
                    update(DeviceToken)
                    .where(DeviceToken.token.in_(stale_tokens))
                    .values(active=False)
                )
                await session.execute(stmt)
                await session.commit()
            logger.info("Deactivated %d stale FCM tokens", len(stale_tokens))

        logger.info(
            "FCM push sent to %d devices for notification %s", sent_count, notification_id[:8]
        )
