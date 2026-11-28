from app.core.redis import tenant_key

"""
Document Cache — Redis-backed cache for frequently-read, rarely-changing documents.
Eliminates database round-trips on every schedule, cohort,
preflight, and ignition request by caching document data in Redis
with configurable TTLs.

Usage:
    from app.core.doc_cache import get_cached_doc
    subject = await get_cached_doc("subjects", subject_id)
    classroom = await get_cached_doc("classrooms", classroom_id)
"""

import json
import logging
from typing import Any

from app.core.json_serializer import safe_json_dumps

logger = logging.getLogger(__name__)

DEFAULT_CACHE_TTL = 86400


async def get_cached_doc(collection: str, doc_id: str, ttl: int = DEFAULT_CACHE_TTL) -> dict | None:
    from app.core import redis as redis_core

    cache_key = tenant_key(f"doc:{collection}:{doc_id}")

    try:
        redis_client = redis_core.redis_client
        if redis_client:
            cached = await redis_client.get(cache_key)
            if cached:
                cached_data: dict[str, Any] = json.loads(cached)
                return cached_data
    except Exception as e:
        logger.debug("Doc cache miss for %s/%s: %s", collection, doc_id, e)

    return None


async def invalidate_doc_cache(collection: str, doc_id: str) -> None:
    from app.core import redis as redis_core

    cache_key = tenant_key(f"doc:{collection}:{doc_id}")
    try:
        redis_client = redis_core.redis_client
        if redis_client:
            await redis_client.delete(cache_key)
    except Exception as e:
        logger.debug("Failed to invalidate cache for %s/%s: %s", collection, doc_id, e)


async def invalidate_collection_cache(collection: str) -> None:
    from app.core import redis as redis_core

    try:
        redis_client = redis_core.redis_client
        if redis_client:
            pattern = f"doc:{collection}:*"
            cursor = 0
            while True:
                cursor, keys = await redis_client.scan(cursor, match=pattern, count=100)
                if keys:
                    await redis_client.delete(*keys)
                if cursor == 0:
                    break
    except Exception as e:
        logger.debug("Failed to invalidate collection cache for %s: %s", collection, e)
