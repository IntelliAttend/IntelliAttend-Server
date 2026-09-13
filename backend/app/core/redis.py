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
            socket_timeout=None,
            health_check_interval=30,
        )
        # Test connection
        await redis_client.ping()
        logger.info("✅ Redis connected successfully at %s", settings.REDIS_URL)
        return redis_client
    except Exception as e:
        logger.error("❌ Failed to connect to Redis: %s", e)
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
