"""
Document Cache — Redis-backed cache for frequently-read, rarely-changing
Firestore documents (subjects, sections, classrooms, rooms, faculties).

Eliminates N*200ms Firestore round-trips on every schedule, cohort,
preflight, and ignition request by caching document data in Redis
with configurable TTLs.

Usage:
    from app.core.doc_cache import get_cached_doc
    subject = await get_cached_doc("subjects", subject_id)
    classroom = await get_cached_doc("classrooms", classroom_id)
"""

import json
from app.core.json_serializer import safe_json_dumps
import logging

logger = logging.getLogger(__name__)

# Default TTL: 24 hours — these documents change at most once per semester
DEFAULT_CACHE_TTL = 86400


async def get_cached_doc(collection: str, doc_id: str, ttl: int = DEFAULT_CACHE_TTL) -> dict | None:
    """Retrieve a Firestore document, checking Redis cache first.

    Returns the document data as a dict (with ``id`` field injected),
    or None if the document does not exist.

    Cache key format: ``doc:{collection}:{doc_id}``
    """
    from app.core import redis as redis_core
    from app.core.firebase import db

    cache_key = f"doc:{collection}:{doc_id}"

    # Try Redis cache first
    try:
        redis_client = redis_core.redis_client
        if redis_client:
            cached = await redis_client.get(cache_key)
            if cached:
                return json.loads(cached)
    except Exception as e:
        logger.debug("Doc cache miss for %s/%s: %s", collection, doc_id, e)

    # Fall through to Firestore
    try:
        doc = await db.collection(collection).document(doc_id).get()
        if not doc.exists:
            return None
        data = doc.to_dict() or {}
        data["id"] = doc.id

        # Write to Redis cache
        try:
            if redis_client:
                await redis_client.setex(cache_key, ttl, safe_json_dumps(data))
        except Exception as e:
            logger.debug("Failed to cache doc %s/%s: %s", collection, doc_id, e)

        return data
    except Exception as e:
        logger.warning("Firestore lookup failed for %s/%s: %s", collection, doc_id, e)
        return None


async def invalidate_doc_cache(collection: str, doc_id: str) -> None:
    """Remove a cached document (call after updates)."""
    from app.core import redis as redis_core

    cache_key = f"doc:{collection}:{doc_id}"
    try:
        redis_client = redis_core.redis_client
        if redis_client:
            await redis_client.delete(cache_key)
    except Exception as e:
        logger.debug("Failed to invalidate cache for %s/%s: %s", collection, doc_id, e)


async def invalidate_collection_cache(collection: str) -> None:
    """Remove all cached documents in a collection (use sparingly)."""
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
