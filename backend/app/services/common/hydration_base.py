import hashlib
import json
import logging
import time
from typing import Any

from app.core import redis as redis_core
from app.core.database import get_session_factory

logger = logging.getLogger(__name__)

HYDRATION_CACHE_TTL = 300
CACHE_PREFIX = "hydrate"
VERSION_PREFIX = "hydrate:version"


def compute_manifest_hash(payload: dict) -> str:
    exclude = {"manifest_hash", "manifest_version", "current_server_time"}
    filtered = {k: v for k, v in payload.items() if k not in exclude}
    raw = json.dumps(filtered, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def compute_hydration_version(room_id: str, timetable_hash: str, roster_count: int) -> str:
    """Compute a stable version string for a room's hydration package.

    The version changes when timetable or roster data changes.
    Format: "{room_id}:{timetable_hash_first_12}:{roster_count}:{timestamp}"
    """
    short_hash = timetable_hash[:12]
    ts = int(time.time())
    return f"{room_id}:{short_hash}:{roster_count}:{ts}"


async def get_cached(key: str) -> dict[str, Any] | None:
    if not redis_core.redis_client:
        return None
    try:
        data = await redis_core.redis_client.get(redis_core.tenant_key(CACHE_PREFIX, key))
        return json.loads(data) if data else None
    except Exception as e:
        logger.warning("Redis cache read error: %s", e)
        return None


async def set_cache(key: str, data: dict, ttl: int = HYDRATION_CACHE_TTL) -> None:
    if not redis_core.redis_client:
        return
    try:
        await redis_core.redis_client.setex(
            redis_core.tenant_key(CACHE_PREFIX, key), ttl, json.dumps(data, default=str)
        )
    except Exception as e:
        logger.warning("Redis cache write error: %s", e)


async def invalidate_hydration_cache(role: str, user_id: str) -> None:
    key = redis_core.tenant_key(CACHE_PREFIX, role, user_id)
    if redis_core.redis_client:
        try:
            await redis_core.redis_client.delete(key)
        except Exception as e:
            logger.warning("Redis cache invalidation error: %s", e)


async def get_hydration_version(room_id: str) -> dict[str, Any] | None:
    """Get the current hydration version for a room."""
    if not redis_core.redis_client:
        return None
    try:
        data = await redis_core.redis_client.get(redis_core.tenant_key(VERSION_PREFIX, room_id))
        return json.loads(data) if data else None
    except Exception as e:
        logger.warning("Hydration version read error: %s", e)
        return None


async def set_hydration_version(room_id: str, version_data: dict) -> None:
    """Store hydration version for a room (no TTL — persists until invalidated)."""
    if not redis_core.redis_client:
        return
    try:
        await redis_core.redis_client.set(
            redis_core.tenant_key(VERSION_PREFIX, room_id), json.dumps(version_data, default=str)
        )
    except Exception as e:
        logger.warning("Hydration version write error: %s", e)


async def invalidate_hydration_version(room_id: str) -> None:
    """Invalidate hydration version — forces board to re-download on next boot."""
    if not redis_core.redis_client:
        return
    try:
        await redis_core.redis_client.delete(redis_core.tenant_key(VERSION_PREFIX, room_id))
    except Exception as e:
        logger.warning("Hydration version invalidation error: %s", e)


def session_maker():
    """Open an async session for callers that build their own.

    Callers use ``async with session_maker() as session``, so this must
    return a session (a context manager), not the factory. Returning the
    factory made ``async with`` raise ``TypeError`` and silently broke
    faculty/board hydration.

    Named `session_maker`, not `get_session`, on purpose. `app.core.database`
    also exports a `get_session`, and it is an async *generator* — so
    `get_session()()` there is a TypeError, while here it is how you get a
    session. Two same-named helpers with different calling conventions is
    a trap; this one says what it returns.
    """
    return get_session_factory()()
