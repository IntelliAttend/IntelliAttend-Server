"""
Redis Core - Initializes the Redis client for caching and real-time operations
"""

import logging

import redis.asyncio as redis

from app.core.config import settings

logger = logging.getLogger(__name__)

# Global redis client
redis_client: redis.Redis | None = None


async def init_redis():
    """Initialize Redis client"""
    global redis_client
    if not settings.is_redis_active:
        logger.warning("Redis is disabled in settings")
        return None

    try:
        is_external = "upstash" in settings.REDIS_URL.lower() or "rediss://" in settings.REDIS_URL.lower()
        connection_type = "External (Zero-Cost)" if is_external else "Internal (Memorystore)"
        
        # Optimization (P2): Connection Pooling, Retries, and Health Checks
        redis_client = redis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            max_connections=20,
            retry_on_timeout=True,
            socket_keepalive=True,
            socket_timeout=30,
            socket_connect_timeout=10,
            health_check_interval=30,
        )
        # Test connection
        await redis_client.ping()
        logger.info("✅ Redis connected successfully [%s] at %s", connection_type, settings.REDIS_URL.split("@")[-1])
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
