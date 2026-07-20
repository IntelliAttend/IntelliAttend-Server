import asyncio
import logging
from datetime import date, datetime, time, timedelta, timezone

logger = logging.getLogger(__name__)


async def resource_hydration_loop():
    while True:
        try:
            now = datetime.now(timezone.utc)
            target = _next_run(now)
            sleep_seconds = (target - now).total_seconds()
            if sleep_seconds > 0:
                await asyncio.sleep(sleep_seconds)

            await _hydrate_today_resources()

            await asyncio.sleep(86400)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("Resource hydration loop error: %s", e)
            await asyncio.sleep(300)


def _next_run(now: datetime) -> datetime:
    tz = timezone(timedelta(hours=5, minutes=30))
    local_now = now.astimezone(tz)
    target = datetime(
        local_now.year,
        local_now.month,
        local_now.day,
        8,
        30,
        0,
        tzinfo=tz,
    )
    if local_now >= target:
        target += timedelta(days=1)
    return target.astimezone(timezone.utc)


async def _hydrate_today_resources():
    from zoneinfo import ZoneInfo

    from app.core.redis import redis_client

    if not redis_client:
        logger.warning("Redis unavailable — skipping resource hydration")
        return

    target_date = date.today()
    logger.info("Hydrating resources for %s into Redis cache", target_date)

    try:
        from app.models.resource import Resource
        from app.services.storage.resource_cache_service import set_cached_resources
        from sqlalchemy import select

        from app.core.database import get_session_factory

        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(Resource)
                .where(
                    Resource.is_active == True,
                )
                .order_by(Resource.created_at.desc())
                .limit(200)
            )
            result = await session.execute(stmt)
            resources = result.scalars().all()

        resource_list = []
        for r in resources:
            resource_list.append(
                {
                    "id": r.id,
                    "institution_id": r.institution_id,
                    "faculty_id": r.faculty_id,
                    "file_name": r.file_name,
                    "file_size": r.file_size,
                    "mime_type": r.mime_type,
                    "scope": r.scope,
                    "allowed_sections": r.allowed_sections.split(",") if r.allowed_sections else [],
                    "security_status": r.security_status,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
            )

        await set_cached_resources(target_date, resource_list)
        logger.info("Hydrated %d resources into cache for %s", len(resource_list), target_date)

    except Exception as e:
        logger.error("Resource hydration failed: %s", e)


async def hydrate_now():
    await _hydrate_today_resources()
