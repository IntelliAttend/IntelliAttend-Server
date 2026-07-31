"""
IntelliAttend - Main FastAPI Application Entry Point
"""

import asyncio
import json
import logging
import os
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware

# from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.core.config import settings
from app.core.database import close_db, init_db
from app.core.firebase import initialize_firebase
from app.core.limiter import limiter
from app.core.observability import setup_observability as init_observability
from app.core.observability.log_config import (
    log_request_middleware,
    request_trace_id,
    setup_logging,
)
from app.core.observability.metrics import (
    MetricsMiddleware,
    set_active_websockets,
    update_system_stats,
)
from app.core.observability.tracing import shutdown_observability
from app.core.redis import close_redis, init_redis
from app.services.registration_pipeline_service import RegistrationPipelineError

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
    logger.info("Database: PostgreSQL")

    # Initialize Firebase Admin SDK
    initialize_firebase()

    # Initialize PostgreSQL
    await init_db()

    # Initialize Redis
    await init_redis()

    # Get WebSocket manager and start heartbeat + backplane listener
    from app.services.system.websocket_manager import manager

    heartbeat_task = asyncio.create_task(manager.heartbeat())
    await manager.start_backplane_listener()

    # Start system metrics sampling
    async def sample_system_metrics():
        while True:
            try:
                update_system_stats()
                set_active_websockets(len(manager.active_sockets), len(manager.rooms))
            except Exception as e:
                logger.error(f"Error in system metrics loop: {e}")
            await asyncio.sleep(settings.METRICS_SYSTEM_INTERVAL_SECONDS)

    metrics_task = asyncio.create_task(sample_system_metrics())

    # Start Resource Hydration Loop (8:30 AM IST daily)
    from app.services.cron.resource_hydration import resource_hydration_loop

    hydration_task = asyncio.create_task(resource_hydration_loop())

    # Start Timetable Warming Loop (7:00 AM IST daily)
    async def timetable_warming_loop():
        while True:
            try:
                now = datetime.now(ZoneInfo("Asia/Kolkata"))
                target = now.replace(hour=7, minute=0, second=0, microsecond=0)
                if target <= now:
                    target += timedelta(days=1)
                wait_seconds = (target - now).total_seconds()
                logger.info(
                    "Timetable warming next run at %s (in %.0f seconds)", target, wait_seconds
                )
                await asyncio.sleep(wait_seconds)
                from app.services.common.timetable_cache_service import TimetableCacheService

                await TimetableCacheService.warm_today_schedule()
            except Exception as e:
                logger.error("Timetable warming loop error: %s", e)
                await asyncio.sleep(300)

    timetable_warming_task = asyncio.create_task(timetable_warming_loop())

    # Start Stale Board Monitor — every 30 min, auto-terminate sessions for offline boards
    async def stale_board_monitor():
        STALE_THRESHOLD_SECONDS = 2100
        while True:
            try:
                from sqlalchemy import func, select

                from app.core.database import get_session_factory
                from app.models.board_heartbeat import BoardHeartbeat
                from app.services.session_service import SessionService

                factory = get_session_factory()
                async with factory() as session:
                    latest_per_board = (
                        select(
                            BoardHeartbeat.board_id,
                            func.max(BoardHeartbeat.last_heartbeat_at).label("last_hb"),
                        )
                        .group_by(BoardHeartbeat.board_id)
                        .subquery()
                    )
                    q = select(BoardHeartbeat).join(
                        latest_per_board,
                        (BoardHeartbeat.board_id == latest_per_board.c.board_id)
                        & (BoardHeartbeat.last_heartbeat_at == latest_per_board.c.last_hb),
                    )
                    rows = (await session.execute(q)).scalars().all()

                now = datetime.now(UTC)
                stale_ids = []
                for hb in rows:
                    age = (now - hb.last_heartbeat_at).total_seconds()
                    if age > STALE_THRESHOLD_SECONDS:
                        stale_ids.append(hb.board_id)

                if stale_ids:
                    for bid in stale_ids:
                        try:
                            from app.core.redis import redis_client as rc

                            if rc:
                                sess_raw = await rc.get(f"board:session:{bid}")
                                if sess_raw:
                                    sess = json.loads(sess_raw)
                                    sid = sess.get("session_id")
                                    if sid:
                                        await SessionService().end_session(sid, force=True)
                                        logger.warning(
                                            "Stale board=%s auto-terminated session=%s (no heartbeat %ds)",
                                            bid,
                                            sid,
                                            STALE_THRESHOLD_SECONDS,
                                        )
                        except Exception as inner_e:
                            logger.error(
                                "Failed to auto-terminate session for stale board=%s: %s",
                                bid,
                                str(inner_e)[:150],
                            )
            except Exception as outer_e:
                logger.error("Stale board monitor error: %s", str(outer_e)[:200])
            await asyncio.sleep(1800)

    stale_monitor_task = asyncio.create_task(stale_board_monitor())
    logger.info("✅ Stale board monitor started (every 30 min)")

    # Start Session Expiry Scanner — every 5 minutes, auto-close stale sessions
    async def session_expiry_loop():
        while True:
            try:
                from app.services.session_service import SessionService

                closed = await SessionService.expire_stale_sessions()
                if closed > 0:
                    logger.info("Session expiry: auto-closed %d stale session(s)", closed)
            except Exception as e:
                logger.error("Session expiry loop error: %s", str(e)[:200])
            await asyncio.sleep(300)  # every 5 minutes

    session_expiry_task = asyncio.create_task(session_expiry_loop())
    logger.info("✅ Session expiry scanner started (every 5 min)")

    # Start Period Alert Scanner — every 60s, alerts faculty about upcoming periods
    from app.services.notification.period_alert_service import PeriodAlertService

    period_alert_task = asyncio.create_task(PeriodAlertService.run_periodic_check())
    logger.info("✅ Period alert scanner started (every 60s)")

    yield

    # Shutdown
    logger.info("Shutting down IntelliAttend API Server")

    # Cancel background tasks
    heartbeat_task.cancel()
    metrics_task.cancel()
    stale_monitor_task.cancel()
    session_expiry_task.cancel()
    period_alert_task.cancel()

    await close_db()
    await close_redis()

    shutdown_observability()


# Initialize FastAPI app
app = FastAPI(
    title="IntelliAttend API",
    description="IntelliAttend API — Attendance Management System",
    version=settings.VERSION,
    lifespan=lifespan,
)


# Registration Pipeline Error Handler
@app.exception_handler(RegistrationPipelineError)
async def registration_pipeline_error_handler(request: Request, exc: RegistrationPipelineError):
    """Return structured error for registration pipeline failures"""
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={
            "success": False,
            "error_code": exc.code,
            "message": exc.message,
            "trace_id": request_trace_id.get(),
        },
    )


# Global Exception Handler
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Catch-all for unhandled exceptions to prevent silent failures"""
    logger.exception(f"Unhandled exception: {exc}")
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "error_code": "INTERNAL_SERVER_ERROR",
            "message": "An unexpected error occurred. Please try again later.",
            "trace_id": request_trace_id.get(),
        },
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """Return JSON for all HTTP exceptions (prevents proxy HTML bleed-through)"""
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error_code": exc.detail
            if isinstance(exc.detail, str)
            else exc.detail.get("error_code", "ERROR"),
            "message": exc.detail
            if isinstance(exc.detail, str)
            else exc.detail.get("message", str(exc.detail)),
            "trace_id": request_trace_id.get(),
        },
    )


# Metrics & Observability
import secrets

from prometheus_client import make_asgi_app
from starlette.middleware.base import BaseHTTPMiddleware


class ServiceUnavailableMiddleware(BaseHTTPMiddleware):
    """Return 503 JSON when a critical dependency connection fails.

    Catches connection-level errors (Redis, PostgreSQL) that propagate past
    route-level error handling. This ensures the response is always parseable
    JSON — never an HTML proxy error page.
    """

    async def dispatch(self, request: Request, call_next):
        try:
            return await call_next(request)
        except (ConnectionError, TimeoutError, asyncio.TimeoutError, OSError) as exc:
            logger.error("Service unavailable — dependency error: %s", exc)
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "service_unavailable",
                    "retry_after": 30,
                    "trace_id": request_trace_id.get(),
                },
            )


class MetricsAuthMiddleware(BaseHTTPMiddleware):
    """
    Protects the /metrics endpoint with basic auth or IP whitelist.
    In production, only allow Prometheus scraper (configured via METRICS_ALLOWED_IPS).
    """

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith("/metrics"):
            allowed_ips = getattr(settings, "METRICS_ALLOWED_IPS", "").split(",")
            allowed_ips = [ip.strip() for ip in allowed_ips if ip.strip()]

            if allowed_ips:
                client_ip = request.client.host if request.client else ""
                if client_ip not in allowed_ips:
                    return JSONResponse(
                        status_code=status.HTTP_403_FORBIDDEN,
                        content={"detail": "Metrics endpoint access denied"},
                    )
            else:
                metrics_token = getattr(settings, "METRICS_AUTH_TOKEN", "")
                if metrics_token:
                    auth_header = request.headers.get("Authorization", "")
                    expected = f"Bearer {metrics_token}"
                    if not secrets.compare_digest(auth_header, expected):
                        return JSONResponse(
                            status_code=status.HTTP_401_UNAUTHORIZED,
                            content={"detail": "Metrics authentication required"},
                        )

        return await call_next(request)


app.add_middleware(MetricsAuthMiddleware)
app.add_middleware(ServiceUnavailableMiddleware)


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    """
    Rejects requests with body size exceeding the configured limit.
    Prevents DoS via large payload attacks.
    """

    def __init__(self, app, max_size: int = 10 * 1024 * 1024):
        super().__init__(app)
        self.max_size = max_size

    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > self.max_size:
                    return JSONResponse(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        content={"detail": "Request body exceeds maximum allowed size"},
                    )
            except ValueError:
                pass
        return await call_next(request)


app.add_middleware(RequestSizeLimitMiddleware, max_size=50 * 1024 * 1024)
app.mount("/metrics", make_asgi_app())
init_observability(
    app, service_name="intelliattend-api", endpoint=getattr(settings, "OTLP_ENDPOINT", None)
)

# Middleware
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(MetricsMiddleware)

app.middleware("http")(log_request_middleware)

# Security Headers
from app.core.security_headers import SecurityHeadersMiddleware

app.add_middleware(SecurityHeadersMiddleware)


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
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Device-ID",
        "X-Device-Fingerprint",
        "X-Device-Model",
        "X-App-Version",
        "X-Trace-ID",
    ],
)

# Phase 4.3: Payload Compression (Bypass bandwidth bottleneck) — skip /metrics/ for Prometheus scraping
# GZip compression disabled — Prometheus handles its own

# Routes
from app.api.v1 import (
    admin_config,
    auth,
    board,
    device,
    device_token,
    faculty,
    health,
    notifications,
    schedule,
    session,
    student,
    unified_ws,
    user_notifications,
)
from app.api.v1.board_update import router as board_update_router
from app.modules.allocation.router import router as v2_allocation_router
from app.modules.dashboard.router import router as v2_dashboard_router
from app.modules.departments.router import router as v2_departments_router
from app.modules.enrollments.router import router as v2_enrollments_router
from app.modules.faculties.router import router as v2_faculties_router
from app.modules.reports.router import router as v2_reports_router
from app.modules.resources.router import router as resource_router
from app.modules.rooms.router import router as v2_rooms_router
from app.modules.sections.router import router as v2_sections_router
from app.modules.sessions.router import router as v2_sessions_router
from app.modules.settings.router import router as v2_settings_router
from app.modules.smartboards.router import router as v2_smartboards_router
from app.modules.student_resources.router import router as student_resource_router
from app.modules.students.router import router as v2_students_router
from app.modules.subjects.router import router as v2_subjects_router
from app.modules.syllabus.router import router as v2_syllabus_router
from app.modules.timetable.router import router as v2_timetable_router
from app.modules.user_notifications.router import router as v2_user_notifications_router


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


@app.get("/api/v1/time", status_code=status.HTTP_200_OK, tags=["System"])
async def get_server_time():
    """
    High-precision server time for TOTP synchronization (old client compat).
    """
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    return {
        "status": "success",
        "server_time": now.isoformat(),
        "epoch_ms": int(now.timestamp() * 1000),
    }


# ── WebSocket Ticket (board Flutter client expects POST /api/v1/websocket/ticket) ──


from pydantic import BaseModel

from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile


class _WSTicketBody(BaseModel):
    session_id: str | None = None


@app.post("/api/v1/websocket/ticket")
async def create_ws_ticket_global(
    current_user: UserProfile = Depends(role_checker(["board"])),
    body: _WSTicketBody | None = None,
):
    """Short-lived WebSocket ticket for SmartBoard Flutter client."""
    from uuid import uuid4

    from app.core.redis import redis_client as ticket_redis

    session_id = body.session_id if body else ""

    ticket = uuid4().hex[:16]
    ticket_data = json.dumps(
        {
            "user_id": current_user.id,
            "role": "board",
            "session_id": session_id,
        }
    )

    try:
        if ticket_redis:
            await ticket_redis.setex(f"ws_ticket:{ticket}", 120, ticket_data)
        else:
            logger.warning("Redis unavailable — cannot store WS ticket")
            return JSONResponse(
                status_code=503,
                content={
                    "error": "service_unavailable",
                    "message": "Ticket service unavailable. Try again.",
                },
            )
    except Exception as e:
        logger.warning("Redis error for WS ticket: %s", e)
        return JSONResponse(
            status_code=503,
            content={
                "error": "service_unavailable",
                "message": "Ticket service unavailable. Try again.",
            },
        )

    ws_url = f"{settings.WS_BASE_URL}/ws?ticket={ticket}"
    return {"ticket": ticket, "url": ws_url, "expires_in": 120}


# ── Faculty Mobile: Start Existing Session (PREPARING→IGNITING transition) ──


class _StartSessionBody(BaseModel):
    session_id: str
    force: bool = False


@app.post("/api/v1/start-session")
async def start_existing_session(
    current_user: UserProfile = Depends(role_checker(["faculty"])),
    body: _StartSessionBody | None = None,
):
    """
    Transition an existing PREPARING session to IGNITING.
    Called by Faculty Mobile App after session recovery.
    If the session is already IGNITING/ACTIVE, returns as-is.
    If force=True, re-ignites even terminated sessions.
    """
    from app.services.auth.ignition_service import IgnitionService

    if body is None:
        raise HTTPException(status_code=400, detail="Request body required")

    service = IgnitionService()
    result = await service.activate_stored_session(
        session_id=body.session_id,
        faculty_id=current_user.id,
        force=body.force,
    )
    return result


# V1 API Routes — School Operating System
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
app.include_router(session.router, prefix="/api/v1/session", tags=["Sessions"])
app.include_router(schedule.router, prefix="/api/v1/schedule", tags=["Schedule"])
app.include_router(device.router, prefix="/api/v1/device", tags=["SmartBoard Registration"])
app.include_router(board.router, prefix="/api/v1/board", tags=["SmartBoard"])
app.include_router(board_update_router, prefix="/api/v1/board", tags=["Board Updates"])
app.include_router(unified_ws.router, tags=["WebSocket"])
app.include_router(faculty.router, prefix="/api/v1/faculty", tags=["Faculty"])
app.include_router(notifications.router, prefix="/api/v1/board", tags=["Board Notifications"])
app.include_router(device_token.router, prefix="/api/v1", tags=["Device Tokens"])
app.include_router(user_notifications.router, prefix="/api/v1", tags=["Notifications"])
app.include_router(student.router, tags=["Student Self-Service"])

# V2 Admin Module Routers
app.include_router(v2_dashboard_router, prefix="/api", tags=["V2 Admin: Dashboard"])
app.include_router(v2_enrollments_router, prefix="/api", tags=["V2 Admin: Enrollments"])
app.include_router(v2_faculties_router, prefix="/api", tags=["V2 Admin: Faculties"])
app.include_router(v2_rooms_router, prefix="/api", tags=["V2 Admin: Rooms"])
app.include_router(v2_sessions_router, prefix="/api", tags=["V2 Admin: Sessions"])
app.include_router(v2_settings_router, prefix="/api", tags=["V2 Admin: Settings"])
app.include_router(v2_students_router, prefix="/api", tags=["V2 Admin: Students"])
app.include_router(v2_subjects_router, prefix="/api", tags=["V2 Admin: Subjects"])
app.include_router(v2_timetable_router, prefix="/api", tags=["V2 Admin: Timetable"])
app.include_router(v2_smartboards_router, prefix="/api", tags=["V2 Admin: SmartBoards"])
app.include_router(v2_sections_router, prefix="/api", tags=["V2 Admin: Sections"])
app.include_router(v2_departments_router, prefix="/api", tags=["V2 Admin: Departments"])
app.include_router(v2_syllabus_router, prefix="/api", tags=["Syllabus & Curriculum"])
app.include_router(v2_allocation_router, prefix="/api", tags=["V2 Admin: Allocations"])

app.include_router(v2_reports_router, tags=["Faculty: Reports"])
app.include_router(
    v2_user_notifications_router, prefix="/api", tags=["V2 Admin: User Notifications"]
)

# V1 Faculty Resources Router
app.include_router(resource_router, tags=["Faculty: Resources"])

# V1 Admin Board Config Router
app.include_router(admin_config.router, prefix="/api/v1/admin", tags=["Admin: Board Config"])

# V1 Student Resources Router
app.include_router(student_resource_router, tags=["Student: Resources"])


# ── Slot Definitions (Time blueprint) ─────────────────────────────────────────
from app.core.rbac.clearance import verify_clearance_axis


@app.get("/api/v1/admin/slot-definitions")
async def get_slot_definitions(
    ctx=Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:read"],
            min_clearance=1,
        )
    ),
):
    from app.services.academic.slot_definition_service import SlotDefinitionService

    defs = await SlotDefinitionService.get_definitions("default")
    if not defs:
        return {"slots": []}
    return defs


@app.put("/api/v1/admin/slot-definitions")
async def update_slot_definitions(
    body: dict,
    ctx=Depends(
        verify_clearance_axis(
            required_axis=["infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    from app.services.academic.slot_definition_service import SlotDefinitionService

    new_slots = body.get("slots", [])
    updated_ids = await SlotDefinitionService.save_definitions("default", new_slots)
    return {"message": "Blueprint saved", "updated_slot_ids": updated_ids}


@app.get("/", tags=["Root"])
async def root():
    return {
        "message": "Welcome to IntelliAttend API v2.1 (Optimized)",
        "version": "2.1.0",
        "docs": "/docs",
    }


@app.post("/api/v2/system/version-check", tags=["System"])
async def version_check(body: dict):
    """Version check endpoint for the mobile app."""
    current_version = body.get("current_version") or body.get("app_version") or "0.0.0"
    minimum = settings.MINIMUM_REQUIRED_VERSION
    latest = settings.LATEST_VERSION

    try:
        inst_parts = [int(x) for x in current_version.split(".")]
        min_parts = [int(x) for x in minimum.split(".")]
        max_len = max(len(inst_parts), len(min_parts))
        while len(inst_parts) < max_len:
            inst_parts.append(0)
        while len(min_parts) < max_len:
            min_parts.append(0)
        is_valid = inst_parts >= min_parts
    except (ValueError, AttributeError):
        is_valid = True

    if not is_valid:
        return {
            "success": True,
            "update_required": True,
            "action": "FORCE_UPDATE",
            "minimum_required_version": minimum,
            "latest_version": latest,
            "download_url": settings.APK_DOWNLOAD_URL or None,
            "force_update": True,
            "message": f"Your app version ({current_version}) is no longer supported. Please update to version {latest}.",
        }

    return {
        "success": True,
        "update_required": False,
        "action": "ALLOW_ACCESS",
        "minimum_required_version": minimum,
        "latest_version": latest,
        "download_url": None,
        "force_update": False,
        "message": "",
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG)
