"""
L1 in-memory cache for session:{id} HSET reads.

Every student scan does an HGETALL session:{id} to read session metadata
(hardware_id, expected_count, geofence) that doesn't change mid-session.

In a 60-student class this means 60 identical HGETALL calls.
This L1 cache eliminates 59 of them: the first scan fetches
from Redis, the next 59 read from process-local RAM.

Thread-safety: asyncio runs one coroutine at a time per event
loop. No locks needed.
"""

import asyncio
import json
import logging
import time
from typing import Any

import redis.asyncio as aioredis

logger = logging.getLogger(__name__)

L1_TTL_SECONDS = 15
PUBSUB_CHANNEL = "session:events"

_cache: dict[str, tuple[float, dict[str, str]]] = {}

_invalidator_task: asyncio.Task | None = None


def _belongs_to_current_tenant(state: dict[str, str]) -> bool:
    """Reject session state that belongs to another campus.

    A hash written before the tenant stamp existed carries no
    ``institution_id``; those expire within the session TTL, so they are
    allowed rather than silently breaking a live classroom.
    """
    owner = state.get("institution_id")
    if not owner:
        return True

    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    if ctx is None or ctx.status == "platform":
        # No tenant on the stack: a platform-level or device-level reader.
        return True
    return owner == ctx.tenant_id


async def get_session_hset(
    session_id: str,
    redis: aioredis.Redis | None = None,
) -> dict[str, str] | None:
    """Fetch session:{id} HSET via L1 → L2 (Redis), never Firestore.

    Args:
        session_id: The session to look up.
        redis: Optional Redis client override. When provided, avoids
               a second import so that tests which patch the caller's
               redis_client reference work correctly.

    Returns a decoded {str: str} dict matching the Redis HSET layout,
    or None when the key does not exist or Redis is unavailable.
    """
    now = time.monotonic()

    entry = _cache.get(session_id)
    if entry:
        expires_at, data = entry
        if now < expires_at:
            # The L1 hit skips Redis, so it must still be checked: the cache
            # is shared by every campus in this process.
            if not _belongs_to_current_tenant(data):
                return None
            return data
        del _cache[session_id]

    r = redis
    if r is None:
        from app.core.redis import redis_client as r

    if not r:
        return None

    raw = await r.hgetall(f"session:{session_id}")
    if not raw:
        return None

    data = {}
    for k, v in raw.items():
        if isinstance(k, bytes):
            k = k.decode()
        if isinstance(v, bytes):
            v = v.decode()
        data[k] = v

    # A session id is globally unique, so a caller from another campus could
    # name another campus's session. The hash carries the owning
    # institution; a mismatch means this session is not ours to read.
    if not _belongs_to_current_tenant(data):
        return None

    _cache[session_id] = (now + L1_TTL_SECONDS, data)
    return data


def invalidate_session(session_id: str) -> None:
    """Purge session from L1 cache — called by end_active_session."""
    _cache.pop(session_id, None)


def clear_all() -> None:
    """Wipe entire L1 cache — used in tests and shutdown."""
    _cache.clear()


# ── Redis Pub/Sub Invalidator ────────────────────────────────────────────
# When a session ends, every FastAPI instance must immediately purge its
# L1 cache so that no "ghost scan" can succeed.  The publisher broadcasts
# on session:events; every subscriber instance invalidates on receipt.


async def _pubsub_listener() -> None:
    """Background task: subscribe to session:events and purge L1 cache.

    Wrapped in a while True / try-except / sleep(5) recovery loop so that
    a transient Redis connection drop does not silently kill the listener.
    """
    from app.core.redis import redis_client as r

    if not r:
        logger.warning("Cache invalidator: Redis unavailable, skipping")
        return

    while True:
        try:
            pubsub = r.pubsub()
            await pubsub.subscribe(PUBSUB_CHANNEL)
            logger.info("Cache invalidator: listening on %s", PUBSUB_CHANNEL)
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                try:
                    data = json.loads(message["data"])
                    session_id = data.get("session_id")
                    if session_id:
                        invalidate_session(session_id)
                        logger.debug(
                            "Cache invalidator: purged L1 for %s",
                            session_id,
                        )
                except (json.JSONDecodeError, KeyError):
                    logger.debug("Cache invalidator: bad message %s", message.get("data"))
        except asyncio.CancelledError:
            logger.debug("Cache invalidator: cancelled")
            return
        except Exception as e:
            logger.warning(
                "Cache invalidator: listener crashed (%s), restarting in 5s",
                e,
            )

        await asyncio.sleep(5)


def start_cache_invalidator() -> None:
    """Launch the Pub/Sub listener as a background task."""
    global _invalidator_task
    if _invalidator_task is not None:
        return
    _invalidator_task = asyncio.create_task(_pubsub_listener())
    logger.debug("Cache invalidator: started")


async def stop_cache_invalidator() -> None:
    """Cancel the Pub/Sub listener."""
    global _invalidator_task
    if _invalidator_task is None:
        return
    _invalidator_task.cancel()
    try:
        await _invalidator_task
    except asyncio.CancelledError:
        pass
    _invalidator_task = None
    logger.debug("Cache invalidator: stopped")
