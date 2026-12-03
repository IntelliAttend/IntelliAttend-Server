import logging
from datetime import UTC, datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext, authorize
from app.core.database import get_db
from app.core.tenancy.repository import scope_select
from app.models.notification import StoredNotification
from app.models.notification_delivery import NotificationDelivery
from app.models.notification_master import NotificationMaster
from app.models.notification_metric import NotificationMetric
from app.models.notification_preference import NotificationPreference
from app.models.user import User
from app.schemas.notification_schema import (
    NotificationAdminDetailResponse,
    NotificationCreateRequest,
    NotificationDeliveryStats,
    NotificationInboxItem,
    NotificationInboxResponse,
    NotificationListResponse,
    NotificationMetricResponse,
    NotificationPreferenceResponse,
    NotificationPreferenceUpdateRequest,
    NotificationResponse,
)
from app.services.notification.notification_fanout_service import NotificationFanoutService

logger = logging.getLogger(__name__)
router = APIRouter()


async def _update_delivery_tracking(
    notification_id: str,
    user_id: str,
    action: str,
    db_session: AsyncSession,
):
    now = datetime.now(UTC)

    stmt = scope_select(select(NotificationDelivery), NotificationDelivery).where(
        NotificationDelivery.notification_id == notification_id,
        NotificationDelivery.user_id == user_id,
    )
    result = await db_session.execute(stmt)
    delivery = result.scalar_one_or_none()

    if delivery:
        if action == "read" and not delivery.read:
            delivery.read = True
            delivery.read_at = now
        elif action == "acknowledge" and not delivery.acknowledged:
            delivery.acknowledged = True
            delivery.acknowledged_at = now
        elif action == "dismiss" and not delivery.dismissed:
            delivery.dismissed = True
            delivery.dismissed_at = now

    metric_stmt = scope_select(select(NotificationMetric), NotificationMetric).where(
        NotificationMetric.notification_id == notification_id,
    )
    metric_result = await db_session.execute(metric_stmt)
    metric = metric_result.scalar_one_or_none()

    if metric:
        if action == "read":
            metric.read_count = (metric.read_count or 0) + 1
        elif action == "acknowledge":
            metric.ack_count = (metric.ack_count or 0) + 1
        elif action == "dismiss":
            metric.dismiss_count = (metric.dismiss_count or 0) + 1
        metric.updated_at = now


async def _get_institution_id(user_id: str, db_session: AsyncSession) -> str:
    result = await db_session.execute(scope_select(select(User.institution_id), User).where(User.id == user_id))
    inst_id = result.scalar_one_or_none()
    return inst_id or "unknown"


# ── Create + Dispatch Notification ─────────────────────────────────────


@router.post("/notifications", response_model=dict[str, Any], status_code=status.HTTP_201_CREATED)
async def create_notification(
    request: NotificationCreateRequest,
    ctx: AuthContext = Depends(authorize()),
    db_session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if request.priority not in ("P1", "P2", "P3"):
        raise HTTPException(status_code=400, detail="Invalid priority. Must be P1, P2, or P3.")

    institution_id = await _get_institution_id(ctx.user_id, db_session)

    notif_id = await NotificationFanoutService.create_and_dispatch(
        request=request,
        created_by=ctx.user_id,
        institution_id=institution_id,
    )

    return {
        "id": notif_id,
        "status": "ACTIVE",
        "created_at": datetime.now(UTC).isoformat(),
    }


# ── List Notifications (Admin) ─────────────────────────────────────────


@router.get("/notifications", response_model=NotificationListResponse)
async def list_notifications(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_filter: str | None = Query(None, alias="status"),
    priority_filter: str | None = Query(None, alias="priority"),
    notification_type: str | None = Query(None),
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> NotificationListResponse:
    institution_id = await _get_institution_id(ctx.user_id, db_session)

    stmt = scope_select(select(NotificationMaster), NotificationMaster).where(NotificationMaster.institution_id == institution_id)

    if status_filter:
        stmt = stmt.where(NotificationMaster.status == status_filter)
    if priority_filter:
        stmt = stmt.where(NotificationMaster.priority == priority_filter)
    if notification_type:
        stmt = stmt.where(NotificationMaster.notification_type == notification_type)

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_result = await db_session.execute(count_stmt)
    total = total_result.scalar() or 0

    stmt = (
        stmt.order_by(NotificationMaster.created_at.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
    )
    result = await db_session.execute(stmt)
    notifications = list(result.scalars().all())

    items = [NotificationResponse.model_validate(n) for n in notifications]

    return NotificationListResponse(notifications=items, total=total)


# ── Get Single Notification ────────────────────────────────────────────


@router.get("/notifications/{notification_id}", response_model=NotificationAdminDetailResponse)
async def get_notification(
    notification_id: str,
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> NotificationAdminDetailResponse:
    institution_id = await _get_institution_id(ctx.user_id, db_session)

    stmt = scope_select(select(NotificationMaster), NotificationMaster).where(
        NotificationMaster.id == notification_id,
        NotificationMaster.institution_id == institution_id,
    )
    result = await db_session.execute(stmt)
    notif = result.scalar_one_or_none()
    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found.")

    delivery_stmt = select(
        func.count(NotificationDelivery.id).label("total"),
        func.count(NotificationDelivery.id)
        .filter(NotificationDelivery.read == True)
        .label("read_count"),
        func.count(NotificationDelivery.id)
        .filter(NotificationDelivery.acknowledged == True)
        .label("ack_count"),
        func.count(NotificationDelivery.id)
        .filter(NotificationDelivery.dismissed == True)
        .label("dismiss_count"),
    ).where(NotificationDelivery.notification_id == notification_id)

    delivery_result = await db_session.execute(delivery_stmt)
    row = delivery_result.one()

    total = row.total or 0
    read_count = row.read_count or 0
    stats = NotificationDeliveryStats(
        total_recipients=total,
        read_count=read_count,
        acknowledged_count=row.ack_count or 0,
        dismissed_count=row.dismiss_count or 0,
        read_percentage=round((read_count / max(total, 1)) * 100, 1),
    )

    return NotificationAdminDetailResponse(
        **NotificationResponse.model_validate(notif).model_dump(),
        delivery_stats=stats,
    )


# ── Update Status (State Machine) ──────────────────────────────────────


@router.patch("/notifications/{notification_id}/status", response_model=dict[str, str])
async def update_notification_status(
    notification_id: str,
    status_body: dict[str, str],
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> dict[str, str]:
    new_status = status_body.get("status", "").upper()
    valid_statuses = {"DRAFT", "SCHEDULED", "DISPATCHING", "ACTIVE", "EXPIRED", "ARCHIVED"}
    if new_status not in valid_statuses:
        raise HTTPException(status_code=400, detail=f"Invalid status: {new_status}")

    stmt = scope_select(select(NotificationMaster), NotificationMaster).where(NotificationMaster.id == notification_id)
    result = await db_session.execute(stmt)
    notif = result.scalar_one_or_none()
    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found.")

    allowed: dict[str, list[str]] = {
        "DRAFT": ["SCHEDULED", "DISPATCHING", "ARCHIVED"],
        "SCHEDULED": ["DISPATCHING", "ARCHIVED"],
        "DISPATCHING": ["ACTIVE"],
        "ACTIVE": ["EXPIRED"],
        "EXPIRED": ["ARCHIVED"],
    }

    if new_status not in allowed.get(notif.status, []):
        raise HTTPException(
            status_code=422,
            detail=f"ILLEGAL_TRANSITION_{notif.status}_{new_status}",
        )

    stmt = (
        update(NotificationMaster)
        .where(NotificationMaster.id == notification_id)
        .values(status=new_status, updated_at=datetime.now(UTC))
    )
    await db_session.execute(stmt)
    await db_session.commit()

    return {"status": new_status}


# ── User Inbox (owns stored_notifications) ────────────────────────────


@router.get("/user/notifications", response_model=NotificationInboxResponse)
async def user_inbox(
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    unread_first: bool = Query(True),
    type_filter: str | None = Query(None, alias="type"),
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> NotificationInboxResponse:
    stmt = scope_select(select(StoredNotification), StoredNotification).where(
        StoredNotification.user_id == ctx.user_id,
    )

    if type_filter:
        stmt = stmt.where(StoredNotification.type == type_filter)

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_result = await db_session.execute(count_stmt)
    total = total_result.scalar() or 0

    if unread_first:
        stmt = stmt.order_by(StoredNotification.read.asc(), StoredNotification.created_at.desc())
    else:
        stmt = stmt.order_by(StoredNotification.created_at.desc())

    stmt = stmt.offset((page - 1) * per_page).limit(per_page)
    result = await db_session.execute(stmt)
    items = list(result.scalars().all())

    inbox_items = [NotificationInboxItem.model_validate(n) for n in items]

    unread_count = sum(1 for n in inbox_items if not n.read)

    return NotificationInboxResponse(
        notifications=inbox_items,
        total=total,
        unread_count=unread_count,
    )


# ── Mark Read ──────────────────────────────────────────────────────────


@router.patch("/user/notifications/{notification_id}/read", response_model=dict[str, str])
async def mark_read(
    notification_id: str,
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> dict[str, str]:
    now = datetime.now(UTC)
    stmt = scope_select(select(StoredNotification), StoredNotification).where(
        StoredNotification.id == notification_id,
        StoredNotification.user_id == ctx.user_id,
    )
    result = await db_session.execute(stmt)
    notif = result.scalar_one_or_none()

    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found.")

    notif.read = True
    notif.read_at = now
    await _update_delivery_tracking(notification_id, ctx.user_id, "read", db_session)
    await db_session.commit()

    return {"status": "read"}


# ── Acknowledge ────────────────────────────────────────────────────────


@router.patch("/user/notifications/{notification_id}/acknowledge", response_model=dict[str, str])
async def acknowledge_notification(
    notification_id: str,
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> dict[str, str]:
    now = datetime.now(UTC)
    stmt = scope_select(select(StoredNotification), StoredNotification).where(
        StoredNotification.id == notification_id,
        StoredNotification.user_id == ctx.user_id,
    )
    result = await db_session.execute(stmt)
    notif = result.scalar_one_or_none()

    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found.")

    notif.acknowledged = True
    notif.acknowledged_at = now
    await _update_delivery_tracking(notification_id, ctx.user_id, "acknowledge", db_session)
    await db_session.commit()

    return {"status": "acknowledged"}


# ── Dismiss ────────────────────────────────────────────────────────────


@router.patch("/user/notifications/{notification_id}/dismiss", response_model=dict[str, str])
async def dismiss_notification(
    notification_id: str,
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> dict[str, str]:
    now = datetime.now(UTC)
    stmt = scope_select(select(StoredNotification), StoredNotification).where(
        StoredNotification.id == notification_id,
        StoredNotification.user_id == ctx.user_id,
    )
    result = await db_session.execute(stmt)
    notif = result.scalar_one_or_none()

    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found.")

    notif.dismissed = True
    notif.dismissed_at = now
    await _update_delivery_tracking(notification_id, ctx.user_id, "dismiss", db_session)
    await db_session.commit()

    return {"status": "dismissed"}


# ── Notification Preferences ──────────────────────────────────────────


@router.get("/notifications/preferences", response_model=list[NotificationPreferenceResponse])
async def get_preferences(
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> list[NotificationPreferenceResponse]:
    stmt = scope_select(select(NotificationPreference), NotificationPreference).where(
        NotificationPreference.user_id == ctx.user_id,
    )
    result = await db_session.execute(stmt)
    prefs = list(result.scalars().all())

    if not prefs:
        institution_id = await _get_institution_id(ctx.user_id, db_session)
        defaults = [
            NotificationPreference(
                user_id=ctx.user_id,
                institution_id=institution_id,
                channel="ws",
                priority_min="P3",
                enabled=True,
            ),
            NotificationPreference(
                user_id=ctx.user_id,
                institution_id=institution_id,
                channel="fcm",
                priority_min="P2",
                enabled=True,
            ),
            NotificationPreference(
                user_id=ctx.user_id,
                institution_id=institution_id,
                channel="email",
                priority_min="P2",
                enabled=True,
            ),
        ]
        for p in defaults:
            db_session.add(p)
        await db_session.commit()
        prefs = defaults

    return [NotificationPreferenceResponse.model_validate(p) for p in prefs]


@router.patch("/notifications/preferences", response_model=NotificationPreferenceResponse)
async def update_preferences(
    request: NotificationPreferenceUpdateRequest,
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> NotificationPreferenceResponse:
    stmt = scope_select(select(NotificationPreference), NotificationPreference).where(
        NotificationPreference.user_id == ctx.user_id,
        NotificationPreference.channel == request.channel,
    )
    result = await db_session.execute(stmt)
    pref = result.scalar_one_or_none()

    institution_id = await _get_institution_id(ctx.user_id, db_session)

    if pref:
        pref.priority_min = request.priority_min
        pref.enabled = request.enabled
    else:
        pref = NotificationPreference(
            user_id=ctx.user_id,
            institution_id=institution_id,
            channel=request.channel,
            priority_min=request.priority_min,
            enabled=request.enabled,
        )
        db_session.add(pref)

    await db_session.commit()
    return NotificationPreferenceResponse.model_validate(pref)


# ── Metrics ────────────────────────────────────────────────────────────


@router.get("/notifications/{notification_id}/metrics", response_model=NotificationMetricResponse)
async def get_metrics(
    notification_id: str,
    db_session: AsyncSession = Depends(get_db),
    ctx: AuthContext = Depends(authorize()),
) -> NotificationMetricResponse:
    stmt = scope_select(select(NotificationMetric), NotificationMetric).where(NotificationMetric.notification_id == notification_id)
    result = await db_session.execute(stmt)
    metric = result.scalar_one_or_none()

    if not metric:
        raise HTTPException(status_code=404, detail="Metrics not found for this notification.")

    return NotificationMetricResponse.model_validate(metric)
