import logging
import os
import time
from datetime import UTC, datetime

import psutil
from fastapi import APIRouter

from app.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()

# Start time for uptime calculation
START_TIME = time.time()


@router.get("/health")
async def health_check():
    """
    Full health check with system metrics and active dependency status.
    Returns HTTP 503 Service Unavailable if critical services are offline.
    """
    status_db = "down"
    status_redis = "down"

    # 1. Check Firestore Connectivity (Spatial Database)
    try:
        from app.core.firebase import db
        # Simple light-weight query to verify connection
        await db.collection("internal").document("health").get()
        status_db = "ready"
    except Exception as e:
        logger.error(f"Health Check: Firestore Down - {e}")

    # 2. Check Redis Connectivity
    try:
        from app.core.redis import get_redis
        redis = await get_redis()
        if redis and await redis.ping():
            status_redis = "ready"
    except Exception as e:
        logger.error(f"Health Check: Redis Down - {e}")

    is_healthy = status_db == "ready" and status_redis == "ready"

    # 3. System Resource Stats
    try:
        process = psutil.Process(os.getpid())
        system_stats = {
            "cpu_percent": psutil.cpu_percent(),
            "memory": {
                "percent": psutil.virtual_memory().percent,
                "process_mb": process.memory_info().rss / 1024 / 1024,
            },
            "disk_percent": psutil.disk_usage("/").percent,
            "threads": process.num_threads(),
        }
    except Exception as e:
        logger.warning(f"Failed to gather system stats: {e}")
        system_stats = {}

    response_data = {
        "status": "ok" if is_healthy else "error",
        "service": "IntelliAttend Backend",
        "version": "2.1.0",
        "env": settings.ENVIRONMENT,
        "uptime_seconds": int(time.time() - START_TIME),
        "timestamp": datetime.now(UTC).isoformat(),
        "dependencies": {"firestore": status_db, "redis": status_redis, "otel_enabled": settings.OTEL_ENABLED},
        "system": system_stats,
    }

    if not is_healthy:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=503, content=response_data)

    return response_data


@router.get("/health/live")
def liveness_check():
    """Simple liveness check for K8s/Load Balancers"""
    return {"status": "alive", "timestamp": datetime.now(UTC).isoformat()}


@router.get("/health/ready")
async def readiness_check():
    """
    Readiness check to ensure dependencies are fully operational.
    Checks Firestore and Redis connectivity.
    """
    status_db = "down"
    status_redis = "down"

    # 1. Check Firestore Connectivity
    try:
        from app.core.firebase import db

        # Simple light-weight query to verify connection
        # We check for a known collection or just a generic 'health' document
        await db.collection("internal").document("health").get()
        status_db = "ready"
    except Exception as e:
        logger.error(f"Readiness Check: Firestore Down - {e}")

    # 2. Check Redis Connectivity
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if redis and await redis.ping():
            status_redis = "ready"
    except Exception as e:
        logger.error(f"Readiness Check: Redis Down - {e}")

    # Determine overall status
    is_ready = status_db == "ready" and status_redis == "ready"

    return {
        "status": "ready" if is_ready else "not_ready",
        "dependencies": {"firestore": status_db, "redis": status_redis},
        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/")
def root():
    """Root endpoint"""
    return {
        "message": "IntelliAttend API is running",
        "version": "2.1.0",
        "docs": "/docs",
        "health": "/health",
    }
