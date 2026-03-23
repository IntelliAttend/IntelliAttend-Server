"""
IntelliAttend - Main FastAPI Application Entry Point
"""
import asyncio
import logging
import sys
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.core.config import settings
from app.core.limiter import limiter
from app.core.logging import request_trace_id, setup_logging
from app.core.metrics_middleware import MetricsMiddleware
from app.core import metrics as app_metrics
import psutil

# Configure structured logging
logging.basicConfig(
    level=logging.INFO if not settings.DEBUG else logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
setup_logging()

logger = logging.getLogger(__name__)

# Database imports removed - using Firestore only
# TODO: Migrate these routers to Firestore
from app.api.v1 import (  # Migrated to Firestore
    analytics,
    auth,
    faculty,
    schedule,
    session,
    student,
    websocket,
)
from app.core.config import settings


from app.core.redis import close_redis, init_redis

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifecycle events for FastAPI app
    """
    # Startup
    logger.info("Starting IntelliAttend API Server")
    logger.info("Database: Cloud Firestore (Project: %s)", settings.FIREBASE_PROJECT_ID)

    # Initialize Redis
    await init_redis()

    # Start token rotation scheduler
    from app.services.token_rotation_scheduler import start_token_rotation
    start_token_rotation()

    # Start Real-Time Telemetry Background Tasks
    from app.services.websocket_manager import manager
    yield
    # Shutdown
    await close_redis()
    logger.info("IntelliAttend API Server Shutdown")
    from app.services.telemetry_service import telemetry
    asyncio.create_task(manager.heartbeat())
    asyncio.create_task(telemetry.throttled_admin_broadcast())

    # Start System Metrics Background Task
    async def sample_system_metrics():
        while True:
            try:
                # Update the global stats that OTel Gauges use via callbacks
                app_metrics.update_system_stats()
                
                # Active WebSockets
                app_metrics.set_active_websockets(len(manager.active_sockets))
            except Exception as e:
                logger.error(f"Error in system metrics loop: {e}")
            await asyncio.sleep(settings.METRICS_SYSTEM_INTERVAL_SECONDS)

    asyncio.create_task(sample_system_metrics())

    yield

    # Shutdown
    logger.info("Shutting down IntelliAttend API Server")

    # Stop token rotation scheduler
    from app.services.token_rotation_scheduler import stop_token_rotation
    stop_token_rotation()

    # Shutdown observability
    from app.core.observability import shutdown_observability
    shutdown_observability()


# Initialize FastAPI app
app = FastAPI(
    title="IntelliAttend API",
    description="Attendance Management System with Firestore",
    version="2.0.0",
    lifespan=lifespan
)

# Set up Metrics Endpoint
from prometheus_client import make_asgi_app
metrics_app = make_asgi_app()
app.mount("/metrics", metrics_app)

# Set up Observability (OpenTelemetry)
from app.core.observability import setup_observability

setup_observability(
    app,
    service_name="intelliattend-api",
    endpoint=getattr(settings, "OTLP_ENDPOINT", None)
)

# Set up rate limiter
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

from app.core.logging import log_request_middleware

# Order matters: Metrics -> Tracing -> Logging
app.add_middleware(MetricsMiddleware)
app.middleware("http")(log_request_middleware)

@app.middleware("http")
async def trace_id_middleware(request: Request, call_next):
    """Inject Trace ID into request context and response headers"""
    trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4()))
    token = request_trace_id.set(trace_id)
    try:
        response = await call_next(request)
        response.headers["X-Trace-ID"] = trace_id
        return response
    finally:
        request_trace_id.reset(token)

# CORS Configuration
if settings.DEBUG:
    allow_origins = ["*"]
else:
    allow_origins = getattr(settings, "CORS_ORIGINS", [])

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Health check endpoint (for monitoring and Cloudflare Tunnel verification)
from app.api.v1 import health

app.include_router(health.router, tags=["Health"])

from app.api.v1 import board, board_websocket

app.include_router(board.router, prefix="/api/v1/board", tags=["SmartBoard v3.1"])
app.include_router(board_websocket.router, prefix="/ws", tags=["SmartBoard WebSocket"])

# Include API routers (only migrated ones)
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
app.include_router(session.router, prefix="/api/v1/session", tags=["Sessions"])
app.include_router(schedule.router, prefix="/api/v1/schedule", tags=["Schedule"])
app.include_router(websocket.router, prefix="/api/v1/websocket", tags=["WebSocket"])
app.include_router(analytics.router, prefix="/api/v1/analytics", tags=["Analytics"])

# Refactored Attendance Controller (Replaces attendance.py and attendance_submission.py)
from app.api.v1 import attendance_controller
from app.modules.attendance.resolution.api import router as sync_router

app.include_router(attendance_controller.router, prefix="/api/v1/attendance", tags=["Attendance"])
app.include_router(sync_router, prefix="/api/v1/sync", tags=["Offline Sync Engine"])

# Validation logging endpoint (for mobile app debugging)
from app.api.v1 import validation_log

app.include_router(validation_log.router, prefix="/api/v1/attendance", tags=["Validation"])


# Student routes
app.include_router(student.router, prefix="/api/v1/student", tags=["Student"])

# Device management routes (INT-QR-IDENTITY-001)
from app.api.v1 import admin_device, student_device
from app.modules.gatepass.router import router as gatepass_router

app.include_router(student_device.router, prefix="/api/v1/student", tags=["Student Device Management"])
app.include_router(admin_device.router, prefix="/api/v1/admin", tags=["Admin Device Management"])
app.include_router(gatepass_router, prefix="/api/v1", tags=["Gate Pass & Perimeter"])

# Infrastructure Management (Phase 2)
from app.api.v1 import admin

app.include_router(admin.router, prefix="/api/v1/admin", tags=["Institutional Onboarding"])

# Super Admin Routes (Strictly Isolated)
from app.api.v1 import infrastructure_provisioning, super_admin

app.include_router(super_admin.router, prefix="/api/v1/super-admin", tags=["Super Admin"])
app.include_router(infrastructure_provisioning.router, prefix="/api/v1/infra", tags=["Infrastructure Provisioning"])

# TODO: Re-enable after migration
app.include_router(faculty.router, prefix="/api/v1/faculty", tags=["Faculty"])


@app.get("/api/v1/time", tags=["SmartBoard v3.1 Fallback"])
async def get_high_precision_server_time():
    """
    UTC Milliseconds source for SmartBoard clock synchronization (Fallback).
    Used if UDP NTP is blocked by firewalls.
    """
    from datetime import UTC, datetime
    return {
        "status": "success",
        "timestamp": int(datetime.now(UTC).timestamp() * 1000)
    }


@app.get("/", tags=["Root"])
async def root():
    """Root endpoint"""
    return {
        "message": "Welcome to IntelliAttend API",
        "version": "2.1.0",
        "docs": "/docs"
    }


@app.get("/health", tags=["Health"])
async def health_check():
    """Health check endpoint"""
    return {
        "status": "ok",
        "service": "IntelliAttend API",
        "version": "1.0.0"
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG
    )
