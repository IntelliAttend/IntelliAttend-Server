"""
Redis Core - Initializes the Redis client for caching and real-time operations
"""

import logging

import redis.asyncio as redis

from app.core.config import settings

logger = logging.getLogger(__name__)

# Global redis client
redis_client: redis.Redis | None = None


async def init_redis() -> redis.Redis | None:
    """Initialize Redis client"""
    global redis_client
    if not settings.REDIS_ENABLED:
        logger.warning("Redis is disabled in settings")
        return None

    try:
        redis_client = redis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            max_connections=500,
            socket_keepalive=True,
            socket_connect_timeout=3,
            socket_timeout=3,
            health_check_interval=30,
        )
        # Test connection
        await redis_client.ping()
        logger.info("✅ Redis connected successfully at %s:%s/%s", redis_client.connection_pool.connection_kwargs.get("host"), redis_client.connection_pool.connection_kwargs.get("port"), redis_client.connection_pool.connection_kwargs.get("db"))
        return redis_client
    except Exception as e:
        logger.error("❌ Failed to connect to Redis: %s", type(e).__name__)
        redis_client = None
        return None


async def close_redis():
    """Close Redis client"""
    global redis_client
    if redis_client:
        await redis_client.close()
        logger.info("Redis connection closed")


async def get_redis() -> redis.Redis | None:
    """Return initialized Redis client"""
    global redis_client
    if redis_client is None:
        # Lazy initialization if needed
        return await init_redis()
    return redis_client


def tenant_key(*parts: str) -> str:
    """Namespace a Redis key to the current tenant.

    One Redis serves every campus, so a key that is not namespaced can be
    read by another school. Section ids and room ids are only unique inside
    a tenant, so ``timetable:today:{date}`` and
    ``hydrate:student:{section_id}`` were previously shared between
    schools - one campus could read another's timetable.

    Every tenant-scoped key goes through here. Keys whose value is already
    globally unique (a random ticket, a session id, a board's user id) may
    stay un-namespaced, but namespacing them costs nothing and keeps the
    rule simple.

    Outside a tenant context the key is prefixed with ``t:no-tenant:`` so it
    can never collide with a real tenant's data.
    """
    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    tenant_id = ctx.tenant_id if ctx and ctx.tenant_id else "no-tenant"
    return ":".join([f"t:{tenant_id}", *[str(part) for part in parts]])
