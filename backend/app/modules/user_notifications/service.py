import logging

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.user import User
from app.schemas.notification_schema import NotificationCreateRequest
from app.services.notification.notification_fanout_service import NotificationFanoutService

logger = logging.getLogger(__name__)


class UserNotificationService:
    @staticmethod
    async def list_for_scope(
        user_ids: set[str] | None = None, limit: int = 100
    ) -> list[dict]:
        """Admin view of stored notifications, narrowed to an org-node scope."""
        from app.models.notification import StoredNotification

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(StoredNotification), StoredNotification)
            if user_ids is not None:
                stmt = stmt.where(
                    StoredNotification.user_id.in_(user_ids) if user_ids else False
                )
            rows = (
                await session.execute(
                    stmt.order_by(StoredNotification.created_at.desc()).limit(limit)
                )
            ).scalars().all()
            return [
                {
                    "id": r.id,
                    "user_id": r.user_id,
                    "title": r.title,
                    "body": r.body,
                    "type": r.type,
                    "priority": r.priority,
                    "read": bool(r.read),
                    "acknowledged": bool(r.acknowledged),
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ]

    @staticmethod
    async def send_to_user(
        admin_uid: str,
        user_id: str,
        title: str,
        body: str,
        priority: str = "P2",
        notification_type: str = "system",
        requires_acknowledgement: bool = False,
        severity: int | None = None,
    ) -> tuple[bool, str]:
        factory = get_session_factory()
        async with factory() as session:
            admin_stmt = scope_select(select(User.institution_id), User).where(User.id == admin_uid)
            admin_result = await session.execute(admin_stmt)
            institution_id = admin_result.scalar()

            if not institution_id:
                return False, "Admin user not found"

            stmt = scope_select(select(User), User).where(
                User.id == user_id,
                User.institution_id == institution_id,
                User.is_active.is_(True),
            )
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()

            if not user and "@" in user_id:
                stmt = scope_select(select(User), User).where(
                    User.email == user_id,
                    User.institution_id == institution_id,
                    User.is_active.is_(True),
                )
                result = await session.execute(stmt)
                user = result.scalar_one_or_none()

        if not user:
            return False, f"User {user_id} not found or inactive in this institution"

        resolved_id = user.id

        request = NotificationCreateRequest(
            title=title,
            body=body,
            priority=priority,
            notification_type=notification_type,
            source_type="admin",
            target_spec={"scope": "users", "refs": [resolved_id]},
            requires_acknowledgement=requires_acknowledgement,
            severity=severity,
        )

        try:
            notif_id = await NotificationFanoutService.create_and_dispatch(
                request=request,
                created_by=admin_uid,
                institution_id=institution_id,
            )
            logger.info("Targeted notification %s sent to user %s", notif_id[:8], user_id)
            return True, notif_id
        except Exception as e:
            logger.error("Failed to send targeted notification to user %s: %s", user_id, e)
            return False, str(e)
