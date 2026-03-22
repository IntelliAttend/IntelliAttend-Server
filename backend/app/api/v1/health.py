import os
import time
import psutil
from datetime import datetime, UTC
from fastapi import APIRouter
from app.core.config import settings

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
        "dependencies": {
            "firestore": db_status,
            "otel_enabled": settings.OTEL_ENABLED
        },
        "system": {
            "cpu_percent": psutil.cpu_percent(),
            "memory": {
                "percent": psutil.virtual_memory().percent,
                "process_mb": process.memory_info().rss / 1024 / 1024
            },
            "disk_percent": psutil.disk_usage("/").percent,
            "threads": process.num_threads()
        }
    }

@router.get("/health/live")
def liveness_check():
    """Simple liveness check for K8s/Load Balancers"""
    return {"status": "alive", "timestamp": datetime.now(UTC).isoformat()}

@router.get("/health/ready")
async def readiness_check():
    """Readiness check to ensure dependencies are up"""
    # Placeholder for actual dependency pings
    return {
        "status": "ready",
        "firestore": "ready",
        "timestamp": datetime.now(UTC).isoformat()
    }

@router.get("/")
def root():
    """Root endpoint"""
    return {
        "message": "IntelliAttend API is running", 
        "version": "2.1.0",
        "docs": "/docs", 
        "health": "/health"
    }
