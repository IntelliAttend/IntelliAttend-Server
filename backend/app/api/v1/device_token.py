import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.device_token import DeviceToken
from app.models.user import User
from app.schemas.auth_schema import UserProfile
from app.schemas.notification_schema import TokenRegisterRequest, TokenRegisterResponse

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "/device/register-token",
    response_model=TokenRegisterResponse,
)
async def register_device_token(
    req: TokenRegisterRequest,
    current_user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    result = await db.execute(select(DeviceToken).where(DeviceToken.token == req.token))
    existing = result.scalar_one_or_none()

    if existing:
        existing.user_id = current_user.id
        existing.active = True
        existing.last_seen = now
        if req.platform:
            existing.platform = req.platform
        await db.commit()
        return TokenRegisterResponse(
            status="updated",
            device_token_id=existing.id,
        )

    user_id = current_user.id
    result = await db.execute(select(User.institution_id).where(User.id == user_id))
    institution_id = result.scalar_one_or_none()
    if not institution_id:
        institution_id = ""

    if req.platform and req.platform != "unknown":
        stale = (
            (
                await db.execute(
                    select(DeviceToken).where(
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
