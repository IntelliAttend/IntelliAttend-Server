import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Response, status

from app.core.authorization import AuthContext, authorize
from app.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("/health")
async def health_check():
    """Public liveness: status + service identity only.

    SECURITY-001: system metrics, environment name and dependency details
    were anonymous reconnaissance data. Detailed diagnostics live behind a
    platform-admin gate on /health/diag, /health/db, /ws/status and /health/auth.
    """
    return {
        "status": "ok",
        "service": "IntelliAttend Backend",
        "version": settings.VERSION,
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "build_time": os.getenv("BUILD_TIME", "unknown"),
        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/health/live")
def liveness_check():
    """Simple liveness check for K8s/Load Balancers"""
    return {"status": "alive", "timestamp": datetime.now(UTC).isoformat()}


@router.get("/health/ready")
async def readiness_check(response: Response):
    """
    Readiness check to ensure dependencies are fully operational.
    Checks PostgreSQL and Redis connectivity.
    """
    status_postgres = "down"
    status_redis = "down"

    # 1. Check PostgreSQL Connectivity
    try:
        from app.core.database import get_engine

        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(__import__("sqlalchemy").text("SELECT 1"))
        status_postgres = "ready"
    except Exception as e:
        logger.error(f"Readiness Check: PostgreSQL Down - {e}")

    # 2. Check Redis Connectivity
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if redis and await redis.ping():
            status_redis = "ready"
    except Exception as e:
        logger.error(f"Readiness Check: Redis Down - {e}")

    # Determine overall status
    is_ready = status_postgres == "ready" and status_redis == "ready"
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ready" if is_ready else "not_ready",
        "dependencies": {"postgres": status_postgres, "redis": status_redis},
        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/ws/status")
async def ws_status(
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    """WebSocket health with connected clients, active rooms, and heartbeat stats."""
    from app.services.system.websocket_manager import WS_INSTANCE_ID, manager

    rooms_info = {}
    board_count = 0
    attendance_count = 0
    section_count = 0
    faculty_count = 0
    user_count = 0

    for room_id, sockets in manager.rooms.items():
        client_count = len(sockets)
        if room_id.startswith("board:"):
            board_count = client_count
        elif room_id.startswith("attendance:"):
            attendance_count = client_count
        elif room_id.startswith("section:"):
            section_count = client_count
        elif room_id.startswith("faculty:"):
            faculty_count = client_count
        elif room_id.startswith("user:"):
            user_count = client_count
        rooms_info[room_id] = client_count

    return {
        "status": "ok",
        "instance_id": WS_INSTANCE_ID,
        "sockets_connected": manager.socket_count(),
        "rooms_active": manager.room_count(),
        "rooms": rooms_info,
        "breakdown": {
            "boards": board_count,
            "attendance": attendance_count,
            "sections": section_count,
            "faculty": faculty_count,
            "users": user_count,
        },
        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/health/auth")
async def auth_health(
    response: Response,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    """Check Firebase Admin SDK is initialized and can verify tokens."""
    import firebase_admin

    checks: dict[str, Any] = {
        "firebase_initialized": False,
        "project_id": None,
        "credentials_loaded": False,
    }

    try:
        if firebase_admin._apps:
            checks["firebase_initialized"] = True
            app = firebase_admin.get_app()
            project_id = app.options.get("projectId") or os.getenv("GOOGLE_CLOUD_PROJECT")
            checks["project_id"] = project_id
            checks["credentials_loaded"] = bool(project_id)
        else:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            checks["error"] = "Firebase Admin SDK not initialized"
    except Exception as e:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        checks["error"] = str(e)

    return {
        "status": "ok"
        if checks["firebase_initialized"] and checks["credentials_loaded"]
        else "not_ready",
        "checks": checks,
        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/health/deploy")
async def deploy_health(
    response: Response,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    """Check deployment configuration is correct."""
    checks: dict[str, Any] = {
        "deploy_key_set": bool(os.environ.get("DEPLOY_KEY")),
        "firebase_credentials_path": os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", ""),
        "firebase_credentials_exist": False,
        "database_url_set": bool(os.environ.get("DATABASE_URL")),
        "environment": settings.ENVIRONMENT,
    }

    # Check if credentials file exists
    creds_path = checks["firebase_credentials_path"]
    if creds_path:
        import pathlib

        checks["firebase_credentials_exist"] = pathlib.Path(creds_path).exists()

    # Check if updates directory is writable
    try:
        import tempfile

        test_path = Path("updates/.health_check_test")
        test_path.parent.mkdir(exist_ok=True)
        test_path.write_text("ok")
        test_path.unlink()
        checks["filesystem_writable"] = True
    except Exception:
        checks["filesystem_writable"] = False

    all_ok = all(
        [
            checks["deploy_key_set"],
            checks["firebase_credentials_exist"],
            checks["database_url_set"],
            checks["filesystem_writable"],
        ]
    )

    if not all_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ok" if all_ok else "not_ready",
        "checks": checks,
        "timestamp": datetime.now(UTC).isoformat(),
    }


def root():
    """Root endpoint"""
    return {
        "message": "IntelliAttend API is running",
        "version": settings.VERSION,
        "docs": "/docs",
        "health": "/health",
    }
