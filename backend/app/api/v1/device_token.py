import logging
import uuid
from datetime import UTC, datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext, authorize
from app.core.database import get_db
from app.core.tenancy.repository import scope_select
from app.models.device_token import DeviceToken
from app.models.user import User
from app.schemas.notification_schema import TokenRegisterRequest, TokenRegisterResponse

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "/device/register-token",
    response_model=TokenRegisterResponse,
)
async def register_device_token(
    req: TokenRegisterRequest,
    ctx: AuthContext = Depends(authorize()),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(UTC)

    result = await db.execute(scope_select(select(DeviceToken), DeviceToken).where(DeviceToken.token == req.token))
    existing = result.scalar_one_or_none()

    if existing:
        existing.user_id = ctx.user_id
        existing.active = True
        existing.last_seen = now
        if req.platform:
            existing.platform = req.platform
        await db.commit()
        return TokenRegisterResponse(
            status="updated",
            device_token_id=existing.id,
        )

    user_id = ctx.user_id
    result = await db.execute(scope_select(select(User.institution_id), User).where(User.id == user_id))
    inst_id = result.scalar_one_or_none()
    institution_id: str = inst_id if inst_id else ""

    if req.platform and req.platform != "unknown":
        stale = (
            (
                await db.execute(
                    scope_select(select(DeviceToken), DeviceToken).where(
                        DeviceToken.user_id == user_id,
                        DeviceToken.platform == req.platform,
                        DeviceToken.active,
                        DeviceToken.token != req.token,
                    )
                )
            )
            .scalars()
            .all()
        )
        for s in stale:
            logger.info("Deactivating stale token %s... for user %s", s.token[:20], user_id)
            s.active = False

    token = DeviceToken(
        id=str(uuid.uuid4()),
        user_id=user_id,
        institution_id=institution_id,
        token=req.token,
        platform=req.platform or "unknown",
        last_seen=now,
        active=True,
    )
    db.add(token)
    await db.commit()
    await db.refresh(token)

    return TokenRegisterResponse(
        status="registered",
        device_token_id=token.id,
    )
