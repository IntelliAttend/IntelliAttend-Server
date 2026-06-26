import hashlib
import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from app.core.database import get_session_factory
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
                stmt = select(User.id, User.role).where(
                    User.institution_id == institution_id,
                    User.is_active.is_(True),
                )
                result = await session.execute(stmt)
                return list(result.all())

            if scope == "users":
                if not refs:
                    return []
                stmt = select(User.id, User.role).where(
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
                stmt = select(User.id, User.role).join(
                    Enrollment, Enrollment.student_id == User.id
                ).where(
                    Enrollment.section_id.in_(refs),
                    Enrollment.status == "active",
                    User.is_active.is_(True),
                )
                result = await session.execute(stmt)
                return list(result.all())

            if scope == "department":
                if not refs:
                    return []
                from app.models.department import Section
                from app.models.enrollment import Enrollment
                stmt = select(User.id, User.role).join(
                    Enrollment, Enrollment.student_id == User.id
                ).join(
                    Section, Section.id == Enrollment.section_id
                ).where(
                    Section.department_id.in_(refs),
                    Enrollment.status == "active",
                    User.is_active.is_(True),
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
        now = datetime.now(timezone.utc).replace(tzinfo=None)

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
                    session.add(NotificationAudienceMember(
                        notification_id=notif_id,
                        user_id=uid,
                        institution_id=institution_id,
                    ))

            metric = NotificationMetric(
                notification_id=notif_id,
                institution_id=institution_id,
                updated_at=now,
            )
            session.add(metric)

            await session.commit()

        display_mode = request.display_mode or DISPLAY_MODE_MAP.get(request.notification_type, "default")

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

        async with factory() as session:
            stmt = select(NotificationMaster).where(NotificationMaster.id == notif_id)
            result = await session.execute(stmt)
            master = result.scalar_one()
            master.status = "ACTIVE"
            master.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
            await session.commit()

        logger.info("Notification %s dispatched to %d users (priority=%s)", notif_id[:8], audience_count, request.priority)
        return notif_id
