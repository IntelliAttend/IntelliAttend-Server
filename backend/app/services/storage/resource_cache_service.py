import json
import logging
from datetime import UTC
from datetime import date as DateType

from app.core import redis as redis_core
from app.core.config import settings

logger = logging.getLogger(__name__)

RESOURCE_CACHE_PREFIX = "resources:today:"
RESOURCE_CACHE_TTL = 43200


def _key(iso_date: str) -> str:
    return f"{RESOURCE_CACHE_PREFIX}{iso_date}"


async def get_cached_resources(target_date: DateType) -> list[dict] | None:
    if not redis_core.redis_client:
        return None
    try:
        data = await redis_core.redis_client.get(_key(target_date.isoformat()))
        if data is None:
            return None
        return json.loads(data) if isinstance(data, str) else json.loads(data.decode())
    except Exception as e:
        logger.warning("Failed to read resource cache for %s: %s", target_date, e)
        return None


async def set_cached_resources(target_date: DateType, resources: list[dict]) -> None:
    if not redis_core.redis_client:
        return
    try:
        await redis_core.redis_client.setex(
            _key(target_date.isoformat()),
            RESOURCE_CACHE_TTL,
            json.dumps(resources, default=str),
        )
    except Exception as e:
        logger.warning("Failed to write resource cache for %s: %s", target_date, e)


async def invalidate_resource_cache(target_date: DateType | None = None) -> None:
    if not redis_core.redis_client:
        return
    try:
        if target_date:
            await redis_core.redis_client.delete(_key(target_date.isoformat()))
            logger.info("Invalidated resource cache for %s", target_date)
        else:
            from datetime import datetime, timezone

            today = datetime.now(UTC).date()
            await redis_core.redis_client.delete(_key(today.isoformat()))
            logger.info("Invalidated today's resource cache")
    except Exception as e:
        logger.warning("Failed to invalidate resource cache: %s", e)


async def get_day_resource_ids(target_date: DateType) -> list[str]:
    key = f"resources:day:{target_date.isoformat()}"
    if not redis_core.redis_client:
        return []
    try:
        ids = await redis_core.redis_client.smembers(key)
        return list(ids) if ids else []
    except Exception as e:
        logger.warning("Failed to get day resource IDs: %s", e)
        return []
