"""
IntelliAttend - Main FastAPI Application Entry Point
"""

import asyncio
import logging
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.core import metrics as app_metrics
from app.core.config import settings
from app.core.limiter import limiter
from app.core.logging import request_trace_id, setup_logging
from app.core.metrics_middleware import MetricsMiddleware
from app.core.redis import close_redis, init_redis
from app.core.security_headers import SecurityHeadersMiddleware

# Configure structured logging
logging.basicConfig(
    level=logging.INFO if not settings.DEBUG else logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
setup_logging()

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifecycle events for FastAPI app
    """
    # Startup
    logger.info("Starting IntelliAttend API Server")
    logger.info("Database: Cloud Firestore (Project: %s)", settings.FIREBASE_PROJECT_ID)

    # Security: warn if QR_SECRET_KEY or RESET_TOKEN_SECRET is still the placeholder
    if settings.QR_SECRET_KEY == "your_qr_secret_here":
        if settings.ENVIRONMENT == "production":
            logger.critical("🚨 QR_SECRET_KEY is still the default placeholder! QR tokens are forgeable. Set QR_SECRET_KEY in environment.")
        else:
            logger.warning("QR_SECRET_KEY is the default placeholder. Override in production via environment variable.")
    if settings.RESET_TOKEN_SECRET == "your_reset_secret_here":
        if settings.ENVIRONMENT == "production":
            logger.critical("🚨 RESET_TOKEN_SECRET is still the default placeholder! Password reset tokens are forgeable.")
        else:
            logger.warning("RESET_TOKEN_SECRET is the default placeholder. Override in production via environment variable.")

    # Initialize Redis
    await init_redis()

    # Token rotation is now TOTP-based — the SmartBoard generates QR codes
    # locally using HMAC-SHA256(session_secret, floor(time/5s)). No server-side
    # scheduler needed. Validation happens in student_scan_service.py.

    # Get WebSocket manager and start heartbeat
    from app.services.websocket_manager import manager

    heartbeat_task = asyncio.create_task(manager.heartbeat())

    # Start system metrics sampling
    async def sample_system_metrics():
        while True:
            try:
                app_metrics.update_system_stats()
                app_metrics.set_active_websockets(len(manager.active_sockets))
            except Exception as e:
                logger.error(f"Error in system metrics loop: {e}")
            await asyncio.sleep(settings.METRICS_SYSTEM_INTERVAL_SECONDS)

    metrics_task = asyncio.create_task(sample_system_metrics())

    # Start the BatchWriter flush loop (v5.3 Scaling Strategy)
    from app.services.batch_writer import BatchWriter

    batch_writer = BatchWriter.get_instance()
    batch_writer_task = asyncio.create_task(batch_writer.start_flush_loop())

    # Start the Attendance Commit Queue worker (v5.3.2 Guaranteed Persistence)
    # This worker pops payloads from the Redis queue and retries failed commits
    # so no attendance record is ever silently dropped.
    from app.services.commit_queue_service import CommitQueueService

    commit_queue_task = asyncio.create_task(CommitQueueService.run_worker_loop())
    logger.info("✅ CommitQueueService worker registered")

    # Start the v2 Audit Worker (durable queue for fast-path scan audit)
    from app.services.audit_worker import AuditWorker

    audit_worker_task = asyncio.create_task(AuditWorker.run_worker_loop())
    logger.info("✅ AuditWorker registered")

    # Start Config Watcher (live-reload trust engine params from Firestore)
    from app.services.config_watcher import start_config_watcher

    await start_config_watcher()

    # Start Board Attendance Worker (deferred Firestore writer for SmartBoard scans)
    from app.services.board_attendance_worker import BoardAttendanceWorker

    board_worker_task = asyncio.create_task(BoardAttendanceWorker.run_worker_loop())
    logger.info("✅ BoardAttendanceWorker registered")

    # Start L1 cache invalidator (Pub/Sub listener for instant cache purge)
    from app.core.session_cache import start_cache_invalidator

    start_cache_invalidator()
    logger.info("✅ Cache invalidator registered")

    # Start Redis WebSocket backplane listener (cross-instance real-time broadcast)
    await manager.start_backplane_listener()
    logger.info("✅ WS backplane listener registered")

    # Start Predictive Warming Service (timetable-aware cache pre-heating)
    from app.services.warming_service import WarmingService

    await WarmingService.start()
    logger.info("✅ WarmingService registered")

    # Start Session Sweeper (lifecycle management for zombie/stale sessions)
    from app.services.session_sweeper import SessionSweeper

    sweeper_task = asyncio.create_task(SessionSweeper.run_forever())
    logger.info("✅ SessionSweeper registered")

    yield

    # Shutdown
    logger.info("Shutting down IntelliAttend API Server")

    # Stop the BatchWriter flush loop
    await batch_writer.stop_flush_loop()
    batch_writer_task.cancel()

    # Stop the Commit Queue worker
    commit_queue_task.cancel()
    try:
        await commit_queue_task
    except asyncio.CancelledError:
        pass

    # Stop the Audit Worker
    audit_worker_task.cancel()
    try:
        await audit_worker_task
    except asyncio.CancelledError:
        pass

    # Stop the Board Attendance Worker
    board_worker_task.cancel()
    try:
        await board_worker_task
    except asyncio.CancelledError:
        pass

    # Stop the Session Sweeper
    sweeper_task.cancel()
    try:
        await sweeper_task
    except asyncio.CancelledError:
        pass

    # Cancel background tasks
    heartbeat_task.cancel()
    metrics_task.cancel()

    # Stop L1 cache invalidator before closing Redis
    from app.core.session_cache import stop_cache_invalidator

    await stop_cache_invalidator()

    # Stop Redis WebSocket backplane listener before closing Redis
    await manager.stop_backplane_listener()

    await close_redis()

    # TOTP-based token rotation has no server-side scheduler — nothing to stop.

    # Stop the Warming Service
    from app.services.warming_service import WarmingService

    await WarmingService.stop()

    # Stop Config Watcher
    from app.services.config_watcher import stop_config_watcher

    await stop_config_watcher()

    # Shutdown observability
    from app.core.observability import shutdown_observability

    shutdown_observability()


# Initialize FastAPI app
app = FastAPI(
    title="IntelliAttend API",
    description="Attendance Management System with Firestore",
    version="2.1.0",
    lifespan=lifespan,
)


# Global Exception Handler
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Catch-all for unhandled exceptions to prevent silent failures.

    NB: We log the exception class + path + trace_id, **not** the formatted
    exception text or `repr(exc)`, because the exception args can carry
    user-supplied data, query parameters, or internal IDs that we don't want
    landing in production log aggregators / SIEM. The full traceback still
    goes to the structured logger via `exc_info=True` for SREs to pull from
    a privileged log store.
    """
    logger.error(
        "Unhandled exception",
        extra={
            "exc_class": exc.__class__.__name__,
            "path": request.url.path,
            "method": request.method,
        },
        exc_info=True,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "error_code": "INTERNAL_SERVER_ERROR",
            "message": "An unexpected error occurred. Please try again later.",
            "trace_id": request_trace_id.get(),
        },
    )


# Metrics & Observability
from prometheus_client import make_asgi_app

from app.core.observability import setup_observability

app.mount("/metrics", make_asgi_app())
setup_observability(
    app, service_name="intelliattend-api", endpoint=getattr(settings, "OTLP_ENDPOINT", None)
)

# Middleware
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(MetricsMiddleware)

# Security Headers (CSP, HSTS, XFO, etc.)
app.add_middleware(SecurityHeadersMiddleware)

# Phase 7.2: HTTPS Enforcement (Strict Production)
if settings.ENVIRONMENT == "production":
    from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware
    app.add_middleware(HTTPSRedirectMiddleware)

from app.core.logging import log_request_middleware

app.middleware("http")(log_request_middleware)


@app.middleware("http")
async def add_ingress_timestamp(request: Request, call_next):
    """
    Step 1: Capture the EXACT millisecond the server received the network packet.
    This prevents students from being rejected due to server queue latency.
    """
    request.state.ingress_time = datetime.now(UTC).timestamp()
    response = await call_next(request)
    return response


@app.middleware("http")
async def trace_id_middleware(request: Request, call_next):
    trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4()))
    token = request_trace_id.set(trace_id)
    try:
        response = await call_next(request)
        response.headers["X-Trace-ID"] = trace_id
        return response
    finally:
        request_trace_id.reset(token)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Phase 4.3: Payload Compression (Bypass bandwidth bottleneck)
app.add_middleware(GZipMiddleware, minimum_size=500)

# Routes
from app.api.v1 import (
    admin,
    admin_device,
    analytics,
    attendance_controller,
    auth,
    board,
    device,
    faculty,
    health,
    infrastructure_provisioning,
    notifications,
    schedule,
    session,
    student,
    student_device,
    super_admin,
    validation_log,
    websocket,
)

# from app.api.v2 import attendance as v2_attendance
from app.modules.attendance.resolution.api import router as sync_router
from app.modules.gatepass.router import router as gatepass_router


# Phase 4.2: Zero-Cold-Start Health Heartbeat
@app.get("/api/v1/health", status_code=status.HTTP_200_OK, tags=["Monitoring"])
async def health_check_v1():
    """
    Lightweight health check for GCP Cloud Scheduler Heartbeat.
    Prevents Cloud Run from spinning down to zero instances.
    """
    return {"status": "ok", "timestamp": datetime.now(UTC).isoformat()}


# Standard Health Router
app.include_router(health.router, tags=["Health"])

# V1 API Routes (Case-insensitive support for Mobile Apps)
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
app.include_router(
    auth.router, prefix="/api/v1/Auth", tags=["Authentication"], include_in_schema=False
)
app.include_router(session.router, prefix="/api/v1/session", tags=["Sessions"])
app.include_router(schedule.router, prefix="/api/v1/schedule", tags=["Schedule"])
app.include_router(websocket.router, prefix="/api/v1/websocket", tags=["WebSocket"])
app.include_router(analytics.router, prefix="/api/v1/analytics", tags=["Analytics"])
app.include_router(board.router, prefix="/api/v1/board", tags=["SmartBoard"])
app.include_router(device.router, prefix="/api/v1/device", tags=["Accountable Devices"])
app.include_router(attendance_controller.router, prefix="/api/v1/attendance", tags=["Attendance"])
app.include_router(sync_router, prefix="/api/v1/sync", tags=["Offline Sync Engine"])
app.include_router(validation_log.router, prefix="/api/v1/attendance", tags=["Validation"])
app.include_router(student.router, prefix="/api/v1/student", tags=["Student"])
app.include_router(
    student_device.router, prefix="/api/v1/student", tags=["Student Device Management"]
)
app.include_router(admin_device.router, prefix="/api/v1/admin", tags=["Admin Device Management"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["Institutional Onboarding"])
app.include_router(super_admin.router, prefix="/api/v1/super-admin", tags=["Super Admin"])
app.include_router(
    infrastructure_provisioning.router, prefix="/api/v1/infra", tags=["Infrastructure Provisioning"]
)
app.include_router(faculty.router, prefix="/api/v1/faculty", tags=["Faculty"])
app.include_router(gatepass_router, prefix="/api/v1", tags=["Gate Pass & Perimeter"])
app.include_router(notifications.router, prefix="/api/v1/admin", tags=["Board Notifications"])

# V2 API Routes — Consolidated, cryptographically enforced
# app.include_router(v2_attendance.router, prefix="/api/v2/attendance", tags=["V2 Attendance"])


@app.get("/api/v1/time", tags=["SmartBoard Sync"])
async def get_high_precision_server_time():
    """UTC Milliseconds source for clock synchronization"""
    return {"status": "success", "timestamp": int(datetime.now(UTC).timestamp() * 1000)}


@app.get("/", tags=["Root"])
async def root():
    return {
        "message": "Welcome to IntelliAttend API v2.1 (Optimized)",
        "version": "2.1.0",
        "docs": "/docs",
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG)
