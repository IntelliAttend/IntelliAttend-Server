from app.core.redis import tenant_key

"""
Geofence utilities — resolves classroom coordinates for the mobile Bouncer.

Coordinates are cached in Redis with a 24-hour TTL since surveyed
coordinates rarely change.
"""

import json
import logging
from typing import Any

from app.core.json_serializer import safe_json_dumps

logger = logging.getLogger(__name__)

_GEOFENCE_CACHE_TTL = 86400


async def fetch_room_geofence(classroom_id: str) -> dict:
    from app.core import redis as redis_core

    cache_key = tenant_key(f"geofence:{classroom_id}")

    try:
        redis_client = redis_core.redis_client
        if redis_client:
            cached = await redis_client.get(cache_key)
            if cached:
                cached_data: dict[str, Any] = json.loads(cached)
                return cached_data
    except Exception as e:
        logger.debug("Geofence cache miss for %s: %s", classroom_id, e)

    result = {"lat": None, "lng": None, "radius": 200}

    try:
        redis_client = redis_core.redis_client
        if redis_client:
            await redis_client.setex(cache_key, _GEOFENCE_CACHE_TTL, safe_json_dumps(result))
    except Exception as e:
        logger.debug("Failed to cache geofence for %s: %s", classroom_id, e)

    return result
