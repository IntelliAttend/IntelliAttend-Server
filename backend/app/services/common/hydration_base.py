import hashlib
import json
import logging
from typing import Any

from app.core.database import get_session_factory
from app.core.redis import redis_client

logger = logging.getLogger(__name__)

HYDRATION_CACHE_TTL = 300
CACHE_PREFIX = "hydrate:"


def compute_manifest_hash(payload: dict) -> str:
    exclude = {"manifest_hash", "manifest_version", "current_server_time"}
    filtered = {k: v for k, v in payload.items() if k not in exclude}
    raw = json.dumps(filtered, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


async def get_cached(key: str) -> dict[str, Any] | None:
    if not redis_client:
        return None
    try:
        data = await redis_client.get(f"{CACHE_PREFIX}{key}")
        return json.loads(data) if data else None
    except Exception as e:
        logger.warning("Redis cache read error: %s", e)
        return None


async def set_cache(key: str, data: dict, ttl: int = HYDRATION_CACHE_TTL) -> None:
    if not redis_client:
        return
    try:
        await redis_client.setex(f"{CACHE_PREFIX}{key}", ttl, json.dumps(data, default=str))
    except Exception as e:
        logger.warning("Redis cache write error: %s", e)


async def invalidate_hydration_cache(role: str, user_id: str) -> None:
    key = f"{CACHE_PREFIX}{role}:{user_id}"
    if redis_client:
        try:
            await redis_client.delete(key)
        except Exception as e:
            logger.warning("Redis cache invalidation error: %s", e)


def get_session():
    return get_session_factory()
