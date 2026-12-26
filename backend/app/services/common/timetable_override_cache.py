"""
Timetable Override Cache — caches today's overrides in Redis so list_slots
doesn't query PostgreSQL on every AdminPanel page load.

Cache key: t:{institution_id}:timetable:overrides:{date}  (tenant_key)
TTL: 12 hours (explicitly invalidated on write via create_or_update_override)
"""

import json
import logging
from datetime import date

from app.core import redis as redis_core
from app.core.tenancy.context import get_tenant_context

logger = logging.getLogger(__name__)

CACHE_PREFIX = "timetable:overrides"
CACHE_TTL = 43200  # 12 hours


def _cache_key(today: date) -> str | None:
    ctx = get_tenant_context()
    if ctx is None or not ctx.tenant_id:
        logger.warning("No tenant context — refusing to use timetable override cache")
        return None
    return redis_core.tenant_key(CACHE_PREFIX, today.isoformat())


async def get_cached_overrides(today: date) -> dict | None:
    key = _cache_key(today)
    if not key or not redis_core.redis_client:
        return None
    try:
        data = await redis_core.redis_client.get(key)
        if data:
            return json.loads(data)  # type: ignore[no-any-return]
    except Exception as e:
        logger.warning("Failed to read override cache: %s", e)
    return None


async def set_cached_overrides(today: date, overrides: dict) -> None:
    key = _cache_key(today)
    if not key or not redis_core.redis_client:
        return
    try:
        await redis_core.redis_client.setex(key, CACHE_TTL, json.dumps(overrides))
    except Exception as e:
        logger.warning("Failed to set override cache: %s", e)


async def invalidate_override_cache(today: date | None = None) -> None:
    ctx = get_tenant_context()
    if ctx is None or not ctx.tenant_id or not redis_core.redis_client:
        return
    try:
        if today:
            key = _cache_key(today)
            if key:
                await redis_core.redis_client.delete(key)
        else:
            pattern = redis_core.tenant_key(CACHE_PREFIX, "*")
            cursor = 0
            while True:
                cursor, keys = await redis_core.redis_client.scan(
                    cursor=cursor, match=pattern, count=100
                )
                if keys:
                    await redis_core.redis_client.delete(*keys)
                if cursor == 0:
                    break
    except Exception as e:
        logger.warning("Failed to invalidate override cache: %s", e)
