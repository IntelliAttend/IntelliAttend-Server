import logging
import os
import time
from datetime import UTC, datetime

import psutil
from fastapi import APIRouter, Response, status

from app.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()

# Start time for uptime calculation
START_TIME = time.time()


@router.get("/health")
async def health_check():
    """
    Full health check with system metrics and dependency status.
    """
    # 1. Check Firestore (Lazy Check via config)
    # In a real app, we'd do a ping, but for now we report config state
    db_status = "configured" if settings.FIREBASE_PROJECT_ID else "not_configured"

    # 2. System Resource Stats
    process = psutil.Process(os.getpid())

    return {
        "status": "ok",
        "service": "IntelliAttend Backend",
        "version": "2.1.0",
        "env": settings.ENVIRONMENT,
        "uptime_seconds": int(time.time() - START_TIME),
        "timestamp": datetime.now(UTC).isoformat(),
        "dependencies": {"firestore": db_status, "otel_enabled": settings.OTEL_ENABLED},
        "system": {
            "cpu_percent": psutil.cpu_percent(),
            "memory": {
                "percent": psutil.virtual_memory().percent,
                "process_mb": process.memory_info().rss / 1024 / 1024,
            },
            "disk_percent": psutil.disk_usage("/").percent,
            "threads": process.num_threads(),
        },
    }


@router.get("/health/live")
def liveness_check():
    """Simple liveness check for K8s/Load Balancers"""
    return {"status": "alive", "timestamp": datetime.now(UTC).isoformat()}


@router.get("/health/ready")
async def readiness_check(response: Response):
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
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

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
