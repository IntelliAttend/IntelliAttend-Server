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
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

# from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import IntegrityError

# Windows' default event loop is the Proactor loop, which psycopg cannot
# use in async mode - the application fails to start against PostgreSQL with
# "Psycopg cannot use the 'ProactorEventLoop' to run in async mode". The
# selector loop can, so a Windows developer gets the same behaviour as the
# Linux container the app actually runs in.
#
# This has to happen before anything creates a loop, which is why it is at
# import time rather than in the startup hook.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from app.core.authorization import AuthContext, authorize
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
from app.core.tenancy.errors import TenancyError
from app.services.onboarding.gate_validator import RawSecretRejectedError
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
    Lifecycle events for FastAPI app — v2 architecture.
    All background tasks managed by TaskSupervisor with proper shutdown.
    """
    # ── Startup ──
    logger.info("Starting IntelliAttend API Server")
    logger.info("Database: PostgreSQL")

    initialize_firebase()
    await init_db()
    await init_redis()

    # ── Row-level security ────────────────────────────────────────────────
    #
    # The tenant session variables are set by the session hook, not here:
    # `app/core/tenant_session.py` installs an `after_begin` hook on the
    # async session class, so EVERY transaction carries
    # `app.current_institution_id` — including the 696 places that build
    # their own session through `get_session_factory()` and would
    # otherwise bypass the FastAPI dependency path.
    #
    # It is installed at import of `app.core.database`, which `init_db()`
    # has already done by the time this line runs.
    #
    # The hook uses `set_config(..., is_local => true)`, NOT `SET LOCAL`.
    # PostgreSQL's SET is a utility statement and does not accept bind
    # parameters, so `SET LOCAL x = :param` is a syntax error that aborts
    # every statement in the transaction.
    #
    # `app.current_user_role` is deliberately NOT set here: migration
    # 0037's permissive policy reads it as `!= ''`, and PostgreSQL ORs
    # permissive policies together, so a non-empty role variable would arm
    # that policy to match every row of every campus. See
    # app/core/tenant_session.py for the full reasoning.
    #
    # The role-scoped policies in app/core/rls.py were removed: nothing read
    # their context variables, and their SQL was not the policy that
    # migration 0066 actually applies.
    logger.info("Row-level security: tenant session hook installed by app.core.database")

    # Wire v2 services
    from app.services.attendance_engine import attendance_engine
    from app.services.board_runtime import board_runtime
    from app.services.ignition_engine import ignition_engine
    from app.services.realtime_gateway import realtime_gateway
    from app.services.runtime_state_store import runtime_state_store
    from app.services.runtime_supervisor import supervisor
    from app.services.session_engine import session_engine

    app.state.runtime_state = runtime_state_store
    app.state.session_manager = session_engine
    app.state.otp_service = ignition_engine
    app.state.board_manager = board_runtime
    app.state.attendance_service = attendance_engine
    app.state.realtime = realtime_gateway

    # System metrics sampler
    async def sample_system_metrics():
        while True:
            try:
                from app.services.system.websocket_manager import manager

                update_system_stats()
                set_active_websockets(len(manager.active_sockets), len(manager.rooms))
            except Exception as e:
                logger.error("Error in system metrics loop: %s", e)
            await asyncio.sleep(settings.METRICS_SYSTEM_INTERVAL_SECONDS)

    # Register background tasks with supervisor
    # The outbox dispatcher retries events whose inline delivery failed.
    from app.core.outbox_dispatcher import dispatch_loop

    supervisor.register("outbox", dispatch_loop, interval=60, owner="OutboxDispatcher")
    supervisor.register("heartbeat", realtime_gateway.heartbeat_loop, owner="RealtimeGateway")
    supervisor.register("backplane", realtime_gateway.start_backplane, owner="RealtimeGateway")
    supervisor.register(
        "session_expiry", session_engine.expire_stale_sessions, interval=300, owner="SessionEngine"
    )
    supervisor.register(
        "stale_board_monitor", board_runtime.check_stale_boards, interval=1800, owner="BoardRuntime"
    )

    # Period alert scanner
    try:
        from app.services.notification.period_alert_service import PeriodAlertService

        supervisor.register(
            "period_alert",
            PeriodAlertService.run_periodic_check,
            interval=60,
            owner="NotificationService",
        )
    except Exception as e:
        logger.warning("Period alert service not available: %s", e)

    # Media push schedule checker
    try:
        from app.modules.media_push.service import MediaPushService

        supervisor.register(
            "media_push_schedule",
            MediaPushService.run_schedule_check,
            interval=60,
            owner="MediaPushService",
        )
    except Exception as e:
        logger.warning("Media push schedule service not available: %s", e)

    supervisor.register(
        "metrics_sampler", sample_system_metrics, interval=15, owner="Observability"
    )

    # Sequence integrity guard — prevents silent attendance data loss from a
    # desynced attendance_records id sequence (PK collisions).
    try:
        from app.services.system.sequence_integrity_service import (
            register_tasks,
            run_startup_check,
        )

        await run_startup_check()
        register_tasks(supervisor)
    except Exception as e:
        logger.warning("Sequence integrity service not available: %s", e)

    await supervisor.start_all()

    # Start L1 session cache PubSub invalidator (was dead code before)
    from app.core.session_cache import start_cache_invalidator

    start_cache_invalidator()

    # Check if slot_definitions are configured (critical for break timers)
    try:
        from app.services.academic.slot_definition_service import SlotDefinitionService

        defs = await SlotDefinitionService.get_definitions()
        if not defs or not defs.get("slots"):
            logger.warning(
                "⚠️  SLOT DEFINITIONS NOT CONFIGURED — break timers will use "
                "gap detection fallback. Run: python scripts/seed_slot_definitions.py"
            )
        else:
            slot_count = len(defs.get("slots", []))
            break_count = sum(1 for s in defs.get("slots", []) if s.get("is_break"))
            logger.info("✅ Slot definitions loaded: %d slots (%d breaks)", slot_count, break_count)
    except Exception as e:
        logger.warning("Could not check slot definitions: %s", e)

    logger.info("✅ All background tasks started (%d tasks)", supervisor.task_count)

    yield

    # ── Shutdown (order matters) ──
    logger.info("Shutting down IntelliAttend API Server")
    await supervisor.stop_all()
    await realtime_gateway.stop_backplane()

    # Stop L1 session cache invalidator
    from app.core.session_cache import stop_cache_invalidator

    await stop_cache_invalidator()

    await close_db()
    await close_redis()
    shutdown_observability()


# Initialize FastAPI app
# SECURITY-002: interactive/OpenAPI docs are a development convenience, not
# a production surface. They enumerate every route to anonymous callers.
_DOCS_ENABLED = settings.ENVIRONMENT.strip().lower() in {
    "development", "local", "test"
}

app = FastAPI(
    title="IntelliAttend API",
    description="IntelliAttend API — Attendance Management System",
    version=settings.VERSION,
    lifespan=lifespan,
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url="/redoc" if _DOCS_ENABLED else None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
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


@app.exception_handler(RawSecretRejectedError)
async def raw_secret_rejected_handler(request: Request, exc: RawSecretRejectedError):
    """Raw credentials are refused without echoing the supplied value."""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "success": False,
            "error_code": RawSecretRejectedError.code,
            "message": str(exc),
            "trace_id": request_trace_id.get(),
        },
    )


# Global Exception Handler
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Catch-all for unhandled exceptions to prevent silent failures.

    CORS headers are stamped manually because this handler's response flows
    back through the outermost ServerErrorMiddleware, which never receives
    the CORSMiddleware's stamped headers (staging draft-save incident).
    """
    logger.exception(f"Unhandled exception: {exc}")
    response = JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "error_code": "INTERNAL_SERVER_ERROR",
            "message": "An unexpected error occurred. Please try again later.",
            "trace_id": request_trace_id.get(),
        },
    )
    origin = request.headers.get("origin")
    if origin and origin in (settings.CORS_ORIGINS or []):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Vary"] = "Origin"
    return response


@app.exception_handler(IntegrityError)
async def integrity_error_handler(request: Request, exc: IntegrityError):
    """Constraint violations as a readable 409.

    Registered for the concrete class (not ``Exception``) so it runs inside
    the CORS middleware. The catch-all handler above sits on the outermost
    ServerErrorMiddleware, whose responses never get CORS headers stamped —
    browsers then report a network failure instead of the real error
    (staging draft-save incident, 2026-12-11).
    """
    logger.warning("Integrity conflict: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "success": False,
            "error_code": "CONFLICT",
            "message": "This change conflicts with existing records (duplicate or referenced data). Please review the details and retry.",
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


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(request: Request, exc: RequestValidationError):
    """Return clean validation errors without leaking raw input internals."""
    errors = []
    for e in exc.errors():
        errors.append({
            "loc": e.get("loc"),
            "msg": e.get("msg"),
            "type": e.get("type"),
        })
    return JSONResponse(
        status_code=422,
        content={
            "success": False,
            "error_code": "VALIDATION_ERROR",
            "message": "Invalid request",
            "errors": errors,
            "trace_id": request_trace_id.get(),
        },
    )


# Tenancy failures (MULTITENANCY.md D7). Cross-tenant reads are 404 so an
# attacker cannot confirm another tenant's IDs exist; module absence is 403
# so the client knows to hide the surface; mismatch/suspension are 403.
_TENANCY_STATUS = {
    "MODULE_NOT_ENABLED": 403,
    "MODULE_READ_ONLY": 403,
    "MODULE_DISABLED": 403,
    "TENANT_MISMATCH": 403,
    "TENANT_SUSPENDED": 403,
    "TENANT_CONTEXT_MISSING": 403,
    "TENANT_NOT_FOUND": 404,
    "NOT_FOUND": 404,
}


@app.exception_handler(TenancyError)
async def tenancy_error_handler(request: Request, exc: TenancyError):
    status_code = _TENANCY_STATUS.get(exc.code, 403)
    logger.warning("Tenancy error %s: %s", exc.code, exc)
    return JSONResponse(
        status_code=status_code,
        content={
            "success": False,
            "error_code": exc.code,
            "message": str(exc),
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
        except (ConnectionError, TimeoutError, OSError) as exc:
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
    Entries may be exact IPs or CIDR ranges (e.g. 172.18.0.0/16) so docker bridge
    gateway IPs (which can shift between deployments) do not break scraping.
    """

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith("/metrics"):
            # METRICS_ALLOWED_IPS may be unset (None) — treat as empty list.
            allowed_ips = (getattr(settings, "METRICS_ALLOWED_IPS", "") or "").split(",")
            allowed_ips = [ip.strip() for ip in allowed_ips if ip.strip()]

            if allowed_ips:
                client_ip = request.client.host if request.client else ""
                if not self._ip_allowed(client_ip, allowed_ips):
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

    @staticmethod
    def _ip_allowed(client_ip: str, allowed: list[str]) -> bool:
        """Match an exact IP or any CIDR range in the allowed list."""
        import ipaddress

        if not client_ip:
            return False
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            return False
        for entry in allowed:
            try:
                if "/" in entry:
                    if addr in ipaddress.ip_network(entry, strict=False):
                        return True
                elif entry == client_ip:
                    return True
            except ValueError:
                continue
        return False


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


@app.middleware("http")
async def tenant_context_middleware(request: Request, call_next):
    """Clear the tenant context when the request is over.

    ``authorize()`` puts the tenant on a context variable. A request that
    ends with that variable still set means any later work on the same
    task - a background job, a scheduler tick, a websocket message - can
    read or write under a tenant that is no longer the caller's.

    Clearing it here means the context always describes *this* request.
    The request handler and its background tasks have already finished by
    the time this runs.
    """
    from app.core.tenancy.context import clear_tenant_context

    try:
        return await call_next(request)
    finally:
        clear_tenant_context()


def _platform_read_is_sensitive(path: str) -> bool:
    """Only genuinely sensitive platform reads earn an audit row.

    The console polls list/dashboard/support endpoints constantly; logging
    every GET floods the audit trail with PLATFORM_READ noise and pushes
    real operator actions out of exports. What matters forensically is who
    read the audit trail itself and who opened a single tenant's detail —
    those stay recorded. Mutations are already audited explicitly by the
    services (PLATFORM_AUDIT_REQUIRED), so nothing else needs this net.
    """
    if "/audit" in path:
        return True
    prefix = "/api/v1/platform/institutions/"
    return path.startswith(prefix) and path.count("/") == prefix.count("/") + 1


@app.middleware("http")
async def platform_read_audit(request: Request, call_next):
    """Record sensitive platform console reads; mutations audit themselves."""
    response = await call_next(request)
    path = request.url.path
    actor = getattr(request.state, "user_id", None)
    if (
        actor
        and path.startswith("/api/v1/platform/")
        and request.method in {"GET", "HEAD"}
        and response.status_code < 400
        and _platform_read_is_sensitive(path)
    ):
        try:
            from app.core.database import get_session_factory
            from app.core.tenancy.context import system_context
            from app.modules.platform.service import record_audit

            factory = get_session_factory()
            async with factory() as session:
                with system_context("platform-read-audit"):
                    await record_audit(
                        session, actor_id=actor, actor_email=None,
                        institution_id=None, action="PLATFORM_READ",
                        detail={"path": path, "method": request.method},
                    )
                    await session.commit()
        except Exception:
            pass  # auditing must never break the response
    return response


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
        "X-Reader-Device-Uid",
        "X-Reader-Secret",
        "X-Org-Unit",
        "X-Impersonation-Session",
        "X-IA-Session",
        "X-Institution-ID",
        "X-Campus-ID",
        # Browser mutations (admissions commit/enrol, fee collect, refunds)
        # send Idempotency-Key; without it here the CORS preflight fails
        # with 400 and the browser never sends the real request.
        "Idempotency-Key",
    ],
    allow_origin_regex=settings.CORS_ORIGIN_REGEX or None,
    max_age=86400,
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
    public_branding,
    schedule,
    session,
    student,
    transport,
    unified_ws,
    user_notifications,
    whatsapp,
)
from app.api.v1 import (
    workflow as workflow_api,
)
from app.api.v1.board_context import router as board_context_router
from app.api.v1.board_security import router as board_security_router
from app.api.v1.board_update import router as board_update_router
from app.api.v1.permissions import router as permissions_router
from app.modules.academics.router import router as academics_router
from app.modules.admin_reports.authority_documents_router import (
    router as authority_documents_router,
)
from app.modules.admin_reports.calendar_actions_router import (
    router as calendar_actions_router,
)
from app.modules.admin_reports.calendar_day_tasks_router import (
    router as calendar_day_tasks_router,
)
from app.modules.admin_reports.calendar_sources_router import (
    router as calendar_sources_router,
)
from app.modules.admin_reports.exam_series_router import (
    router as exam_series_router,
)
from app.modules.admin_reports.exam_sessions_router import (
    router as exam_sessions_router,
)
from app.modules.admin_reports.holidays_router import router as holidays_router
from app.modules.admin_reports.router import router as admin_reports_router
from app.modules.admissions.router import public_router as admissions_public_router
from app.modules.admissions.router import router as admissions_router
from app.modules.allocation.router import router as v2_allocation_router
from app.modules.artifacts.router import router as artifacts_router
from app.modules.campuses.router import router as campuses_router
from app.modules.dashboard.router import router as v2_dashboard_router
from app.modules.departments.router import router as v2_departments_router
from app.modules.discipline.router import router as discipline_router
from app.modules.employees.router import router as employees_router
from app.modules.enrollments.router import router as v2_enrollments_router
from app.modules.exam_management.router import (
    examinations_router as exam_management_examinations_router,
)
from app.modules.exam_management.router import (
    papers_router as exam_management_papers_router,
)
from app.modules.exam_management.router import (
    setup_router as exam_management_setup_router,
)
from app.modules.exam_management.router import (
    templates_router as exam_management_templates_router,
)
from app.modules.exams.router import router as exams_router
from app.modules.exit.router import router as exit_router
from app.modules.faculties.router import router as v2_faculties_router
from app.modules.fees.router import router as fees_router
from app.modules.hod.router import router as hod_router
from app.modules.id_cards.public_router import (
    router as id_cards_public_router,
)
from app.modules.id_cards.public_router import (
    short_router as id_cards_short_router,
)
from app.modules.id_cards.router import router as id_cards_router
from app.modules.idcard_access import platform_router as idcard_access_platform_router
from app.modules.idcard_access import tenant_router as idcard_access_tenant_router
from app.modules.idcard_platform.router import router as idcard_platform_router
from app.modules.institution_settings.router import router as institution_settings_router
from app.modules.integrations.router import (
    public_router as public_api_router,
)
from app.modules.integrations.router import (
    router as integrations_router,
)
from app.modules.leaves.admin_router import router as v2_admin_leaves_router
from app.modules.leaves.faculty_router import router as faculty_leaves_router
from app.modules.leaves.student_router import router as student_leaves_router
from app.modules.me.router import router as me_router
from app.modules.media_push.router import router as v2_media_push_router
from app.modules.messaging.router import router as messaging_router
from app.modules.org.router import router as org_router
from app.modules.platform.router import router as platform_router
from app.modules.principal.router import router as principal_router
from app.modules.progression.router import router as progression_router
from app.modules.reporting.router import router as reporting_router
from app.modules.reports.router import router as v2_reports_router
from app.modules.resources.router import router as resource_router
from app.modules.rfid.router import device_router as rfid_device_router
from app.modules.rfid.router import router as rfid_router
from app.modules.rooms.router import router as v2_rooms_router
from app.modules.sections.router import router as v2_sections_router
from app.modules.sessions.router import router as v2_sessions_router
from app.modules.settings.router import router as v2_settings_router
from app.modules.smartboards.router import router as v2_smartboards_router
from app.modules.student_resources.router import router as student_resource_router
from app.modules.students.router import router as v2_students_router
from app.modules.subjects.router import router as v2_subjects_router
from app.modules.support_router import router as support_router
from app.modules.syllabus.router import router as v2_syllabus_router
from app.modules.timetable.me_router import router as me_timetable_router
from app.modules.timetable.router import router as v2_timetable_router
from app.modules.timetable.version_router import router as v2_timetable_versions_router
from app.modules.user_notifications.router import router as v2_user_notifications_router
from app.modules.withdrawal.router import router as withdrawal_router


# Phase 4.2: Zero-Cold-Start Health Heartbeat
@app.get("/api/v1/health", status_code=status.HTTP_200_OK, tags=["Monitoring"])
async def health_check_v1():
    """
    Lightweight health check for GCP Cloud Scheduler Heartbeat.
    Prevents Cloud Run from spinning down to zero instances.
    """
    return {
        "status": "ok",
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "build_time": os.getenv("BUILD_TIME", "unknown"),
        "timestamp": datetime.now(UTC).isoformat(),
    }


@app.get("/api/v1/health/db", tags=["Health"])
async def health_check_db(
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    """Platform-only DB connectivity check.

    SECURITY-001: this used to be anonymous and returned the database name,
    DB user and server address to anyone. Keep the public /health endpoint
    limited to status + timestamp; diagnostics require a platform admin.
    """
    from sqlalchemy import text

    from app.core.database import get_session_factory

    factory = get_session_factory()
    try:
        async with factory() as session:
            result = await session.execute(
                text("SELECT 1 as ok, current_database(), current_user, inet_server_addr()")
            )
            row = result.one()
            return {
                "status": "ok",
                "database": row[1],
                "user": row[2],
                "server_addr": row[3],
            }
    except Exception as e:
        logger.exception("DB health check failed")
        return {"status": "error", "error": str(e), "type": type(e).__name__}


@app.get("/api/v1/health/diag", tags=["Health"])
async def health_diag(
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    """Platform-only diagnostic. Exposes user rows and schema metadata."""
    from app.modules.platform import service as platform_service

    platform_service.require_super_admin(ctx)
    from sqlalchemy import text

    from app.core.database import get_session_factory

    results = {}
    factory = get_session_factory()
    try:
        async with factory() as session:
            r = await session.execute(
                text(
                    "SELECT id, email, role, firebase_uid, institution_id, name FROM users LIMIT 5"
                )
            )
            rows = r.fetchall()
            results["users"] = [
                {
                    "id": str(row[0]),
                    "email": row[1],
                    "role": row[2],
                    "firebase_uid": row[3],
                    "institution_id": row[4],
                    "name": row[5],
                }
                for row in rows
            ]
            results["user_count"] = len(rows)
    except Exception as e:
        results["users_error"] = f"{type(e).__name__}: {e}"

    try:
        async with factory() as session:
            r = await session.execute(
                text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'users' ORDER BY ordinal_position"
                )
            )
            results["user_columns"] = [row[0] for row in r.fetchall()]
    except Exception as e:
        results["columns_error"] = f"{type(e).__name__}: {e}"

    try:
        async with factory() as session:
            from sqlalchemy import select

            from app.models.user import User

            r = await session.execute(
                select(User).where(User.firebase_uid == "b3SQ25mLRWhriYc4c9FZKKoqvbC3")
            )
            user = r.scalar_one_or_none()
            results["firebase_lookup"] = {
                "found": user is not None,
                "email": user.email if user else None,
                "role": user.role if user else None,
            }
    except Exception as e:
        results["firebase_lookup_error"] = f"{type(e).__name__}: {e}"

    return results


# Standard Health Router
app.include_router(health.router, tags=["Health"])


@app.get("/api/v1/time", status_code=status.HTTP_200_OK, tags=["System"])
async def get_server_time():
    """
    High-precision server time for TOTP synchronization (old client compat).
    """
    from app.core.timekernel.clock import server_time_payload

    return {"status": "success", **server_time_payload()}


# ── WebSocket Ticket (board Flutter client expects POST /api/v1/websocket/ticket) ──


from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize, require_any_permission
from app.core.rbac.permissions import Permission


class _WSTicketBody(BaseModel):
    session_id: str | None = None


@app.post("/api/v1/websocket/ticket")
async def create_ws_ticket_global(
    ctx: AuthContext = Depends(authorize()),
    body: _WSTicketBody | None = None,
):
    """Short-lived WebSocket ticket for SmartBoard Flutter client.

    Boards obtain tickets for themselves (role=board). Admins/ops holding the
    SMARTBOARD_DISPATCH permission may also generate them. Previously this
    required SMARTBOARD_DISPATCH unconditionally, which boards do not have —
    their ticket request returned 403 and the board could never connect WS
    (notifications stayed "queued for delivery upon reconnect").
    """
    from app.core.constants import UserRole

    if ctx.role != UserRole.BOARD and Permission.SMARTBOARD_DISPATCH not in ctx.permissions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to request a board WebSocket ticket",
        )
    from uuid import uuid4

    from app.core.redis import redis_client as ticket_redis

    session_id = body.session_id if body else ""

    ticket = uuid4().hex[:16]
    ticket_data = json.dumps(
        {
            "user_id": ctx.user_id,
            "board_id": ctx.user_id,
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


@app.post("/api/v1/auth/ws-ticket")
async def create_own_ws_ticket(
    ctx: AuthContext = Depends(authorize()),
    body: _WSTicketBody | None = None,
):
    """SECURITY-004: a short-lived, one-time ticket for the CALLER'S OWN role.

    The admin SPA uses this instead of putting its Firebase ID token in the
    WebSocket URL. Tenant/role are resolved from the authenticated user when
    the socket connects, so the ticket itself carries no long-lived secret.
    """
    from uuid import uuid4

    from app.core.redis import redis_client as ticket_redis

    ticket = uuid4().hex[:16]
    ticket_data = json.dumps(
        {
            "user_id": ctx.user_id,
            "role": ctx.role,
            "session_id": (body.session_id if body else None) or "",
        }
    )
    try:
        if not ticket_redis:
            raise RuntimeError("Redis unavailable")
        await ticket_redis.setex(f"ws_ticket:{ticket}", 120, ticket_data)
    except Exception as exc:
        logger.warning("Own WS ticket issue failed: %s", exc)
        return JSONResponse(
            status_code=503,
            content={"error": "service_unavailable", "message": "Ticket service unavailable."},
        )
    return {"ticket": ticket, "expires_in": 120}


# ── Faculty Mobile: Start Existing Session (PREPARING→IGNITING transition) ──


class _StartSessionBody(BaseModel):
    session_id: str
    force: bool = False


@app.post("/api/v1/start-session")
async def start_existing_session(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.SESSION_CREATE])),
    body: _StartSessionBody | None = None,
):
    """
    Transition an existing PREPARING session to IGNITING.
    Called by Faculty Mobile App after session recovery.
    If the session is already IGNITING/ACTIVE, returns as-is.
    If force=True, re-ignites even terminated sessions.
    """
    from app.core.constants import SessionStatus
    from app.services.ignition_engine import ignition_engine
    from app.services.session_engine import session_engine

    if body is None:
        raise HTTPException(status_code=400, detail="Request body required")

    # Look up session in PostgreSQL
    handle = await session_engine.get_session(body.session_id)
    if not handle:
        raise HTTPException(status_code=404, detail="Session not found")

    if handle.faculty_id != ctx.user_id:
        raise HTTPException(status_code=403, detail="Session does not belong to you")

    if handle.status == SessionStatus.ACTIVE:
        from datetime import UTC, datetime, timedelta

        now = datetime.now(UTC)
        return {
            "session_id": body.session_id,
            "state": SessionStatus.ACTIVE,
            "version": 1,
            "server_time": now.isoformat(),
            "otp": "000000",
            "expires_at": (now + timedelta(seconds=180)).isoformat(),
            "seconds_remaining": 0,
        }

    if handle.status == SessionStatus.CLOSED and not body.force:
        raise HTTPException(status_code=400, detail="Session was already ended.")

    # Generate fresh OTP via IgnitionEngine
    result = await ignition_engine.request_ignition(
        smartboard_id="",
        faculty_id=ctx.user_id,
        classroom_id=handle.room_id,
        section_id=handle.section_id,
        subject_id=handle.course_code,
        slot_id=str(handle.slot_id) if handle.slot_id else None,
    )
    return {
        "session_id": result.session_id,
        "state": SessionStatus.IGNITING,
        "version": 1,
        "server_time": datetime.now(UTC).isoformat(),
        "otp": result.otp,
        "expires_at": result.expires_at.isoformat(),
        "seconds_remaining": result.seconds_remaining,
    }


# Event subscribers register themselves on import. Importing the module
# is what wires the handlers into the EventBus.
from app.modules.admissions import subscribers as _admission_subscribers
from app.modules.fees import subscribers as _fee_subscribers
from app.modules.integrations import subscribers as _integration_subscribers
from app.modules.progression import subscribers as _progression_subscribers

_admission_subscribers.register()
_fee_subscribers.register()
_integration_subscribers.register()
_progression_subscribers.register()

# V1 API Routes — School Operating System
# Gate: a tenant without the module gets 403 MODULE_NOT_ENABLED (D7). The menu
# hides, and the API now refuses. Module -> routers wiring (I6).
from app.core.tenancy.context import (
    gated_any_route as _gated_any_route,
)
from app.core.tenancy.context import (
    gated_capability as _gated_capability,
)
from app.core.tenancy.context import (
    gated_client as _gated_client,
)
from app.core.tenancy.context import (
    gated_function as _gated_function,
)
from app.core.tenancy.context import (
    gated_route as _gated_route,
)
from app.core.tenancy.context import (
    gated_scoped_capability as _gated_scoped_capability,
)
from app.core.tenancy.entitlements import Module as _Module

# Every family also carries the scoped capability gate. It is a no-op unless
# the caller supplies X-Org-Unit, but when a node is named it enforces step 4
# of the central pipeline uniformly — one wiring point per family, never a
# check inside endpoint business logic.
_G_CORE = [
    Depends(_gated_route(_Module.ATTENDANCE_CORE)),
    Depends(_gated_scoped_capability("attendance.view")),
]
# Shared by the admissions/fees desk and the attendance spine: neither module
# requires attendance_core any more, so their workflow/documents/exit/progression
# screens must stay reachable on a desk-only tenant.
_G_LIFECYCLE = [
    Depends(_gated_any_route(
        _Module.ATTENDANCE_CORE, _Module.ADMISSIONS,
        _Module.FEES, _Module.EXAMINATIONS,
    ))
]
_G_ADMIN = [
    Depends(_gated_route(_Module.ADMIN_CONSOLE)),
    # Explicit resolved permission (admin console read visibility), not a
    # legacy role name. Held by admin/principal/HOD (report:view) and by the
    # institution-admin persona (room:view); NOT by faculty or exam_cell. The
    # module entitlement alone used to admit any authenticated tenant user.
    Depends(require_any_permission(Permission.REPORT_VIEW, Permission.ROOM_VIEW)),
]
_G_ADMIN_CALENDAR = [
    Depends(_gated_route(_Module.ADMIN_CONSOLE)),
    Depends(require_any_permission(Permission.REPORT_VIEW, Permission.ROOM_VIEW, Permission.CONFIG_UPDATE)),
]
_G_CARDS = [Depends(_gated_route(_Module.ID_CARDS))]
_G_RFID = [Depends(_gated_route(_Module.RFID_ACCESS))]
_G_LEAVES = [
    Depends(_gated_route(_Module.LEAVES)),
    Depends(_gated_capability("leave.approve")),
    Depends(_gated_scoped_capability("leave.approve")),
]
_G_BOARD = [
    Depends(_gated_route(_Module.SMARTBOARD)),
    Depends(_gated_capability("board.display", "board.update")),
    Depends(_gated_scoped_capability("board.display")),
]
_G_NOTIFY = [
    Depends(_gated_route(_Module.NOTIFICATIONS)),
    Depends(_gated_capability("notify.send")),
    Depends(_gated_scoped_capability("notify.send")),
]
_G_RESOURCES = [Depends(_gated_route(_Module.RESOURCES))]
_G_SYLLABUS = [Depends(_gated_route(_Module.SYLLABUS))]
_G_TRANSPORT = [Depends(_gated_route(_Module.TRANSPORT))]
# The student-lifecycle modules have their own gate. They used to be gated
# by attendance_core, which meant buying (or not buying) admissions, fees
# and examinations changed nothing at all - the module code was inert.
_G_ADMISSIONS = [
    Depends(_gated_route(_Module.ADMISSIONS)),
    Depends(_gated_capability("admissions.verify")),
    Depends(_gated_scoped_capability("admissions.verify")),
]
_G_FEES = [
    Depends(_gated_route(_Module.FEES)),
    Depends(_gated_capability("fees.view", "fees.reconcile")),
    Depends(_gated_scoped_capability("fees.view")),
]
_G_EXAMS = [
    Depends(_gated_route(_Module.EXAMINATIONS)),
    Depends(_gated_capability("exams.view", "exams.schedule")),
    Depends(_gated_scoped_capability("exams.view")),
]
# Paper authoring sits behind the same module entitlement, but NOT behind
# the exams.view capability: faculty hold only exam:paper_contribute and
# would otherwise be shut out. Each route enforces its own permission.
_G_EXAM_MANAGEMENT = [Depends(_gated_route(_Module.EXAMINATIONS))]

# App-surface gates: a tenant can switch a whole app or one function off.
_G_STUDENT_APP = [Depends(_gated_client("student_mobile"))]
_G_FACULTY_APP = [Depends(_gated_client("faculty_mobile"))]
_G_BOARD_CLIENT = [Depends(_gated_client("smartboard"))]
_G_BUS_APP = [Depends(_gated_client("bus_unit"))]
_G_STUDENT_TIMETABLE = [
    Depends(_gated_function("student_mobile", "timetable", "/api/v1/student/timetable"))
]
_G_FACULTY_MARK = [
    Depends(_gated_function("faculty_mobile", "mark", "/api/v1/faculty/attendance"))
]
# Persona capability gates. Only explicit OFF switches deny; untouched
# capabilities are a no-op. Reads need view, mutations need publish.
_G_TIMETABLE_CAPABILITY = [
    Depends(_gated_capability("timetable.view", "timetable.publish")),
    # Step 4 of the central gate: scoped capability at the target org node.
    # No-op unless the caller supplies X-Org-Unit, so existing clients are unaffected.
    Depends(_gated_scoped_capability("timetable.view")),
]
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
app.include_router(permissions_router, prefix="/api/v1/auth", tags=["Authorization"])
app.include_router(
    session.router, prefix="/api/v1/session", tags=["Sessions"], dependencies=_G_CORE
)
app.include_router(
    schedule.router, prefix="/api/v1/schedule", tags=["Schedule"], dependencies=_G_CORE
)
app.include_router(
    device.router, prefix="/api/v1/device", tags=["SmartBoard Registration"], dependencies=_G_BOARD
)
app.include_router(
    board.router, prefix="/api/v1/board", tags=["SmartBoard"],
    dependencies=_G_BOARD + _G_BOARD_CLIENT,
)
app.include_router(board_context_router, tags=["SmartBoard Context"], dependencies=_G_BOARD)
app.include_router(board_security_router, tags=["Board Security"], dependencies=_G_BOARD)
app.include_router(
    board_update_router, prefix="/api/v1/board", tags=["Board Updates"], dependencies=_G_BOARD
)
app.include_router(unified_ws.router, tags=["WebSocket"])
app.include_router(
    faculty.router, prefix="/api/v1/faculty", tags=["Faculty"],
    dependencies=_G_CORE + _G_FACULTY_APP + _G_FACULTY_MARK,
)
app.include_router(
    faculty_leaves_router,
    prefix="/api/v1/faculty",
    tags=["Faculty: Leaves"],
    dependencies=_G_LEAVES,
)
app.include_router(
    student_leaves_router,
    prefix="/api/v1/student",
    tags=["Student: Leaves"],
    dependencies=_G_LEAVES,
)
app.include_router(
    notifications.router,
    prefix="/api/v1/board",
    tags=["Board Notifications"],
    dependencies=_G_NOTIFY,
)
app.include_router(
    device_token.router, prefix="/api/v1", tags=["Device Tokens"], dependencies=_G_BOARD
)
app.include_router(
    user_notifications.router, prefix="/api/v1", tags=["Notifications"], dependencies=_G_NOTIFY
)
app.include_router(
    student.router, tags=["Student Self-Service"],
    dependencies=_G_CORE + _G_STUDENT_APP + _G_STUDENT_TIMETABLE,
)
app.include_router(hod_router, prefix="/api", tags=["HOD"], dependencies=_G_CORE)

# Identity cards + physical RFID credentials (ordered-to-issued lifecycle).
app.include_router(id_cards_router, dependencies=_G_CARDS)
app.include_router(idcard_access_tenant_router, dependencies=_G_CARDS)
# Public QR verification: token-authenticated, no user session or tenant gate.
app.include_router(id_cards_public_router)
# Short /v/<token> alias for the flower_new_one QR (same public field set).
app.include_router(id_cards_short_router)
app.include_router(rfid_router, dependencies=_G_RFID)
# Reader device routes authenticate with device credentials only (no user JWT).
app.include_router(rfid_device_router)
app.include_router(principal_router, prefix="/api", tags=["Principal"], dependencies=_G_CORE)

# V2 Admin Module Routers
app.include_router(
    v2_dashboard_router, prefix="/api", tags=["V2 Admin: Dashboard"], dependencies=_G_ADMIN
)
app.include_router(
    v2_enrollments_router, prefix="/api", tags=["V2 Admin: Enrollments"], dependencies=_G_ADMIN
)
app.include_router(
    v2_faculties_router, prefix="/api", tags=["V2 Admin: Faculties"], dependencies=_G_ADMIN
)
app.include_router(v2_rooms_router, prefix="/api", tags=["V2 Admin: Rooms"], dependencies=_G_ADMIN)
app.include_router(
    v2_sessions_router,
    prefix="/api",
    tags=["V2 Admin: Sessions"],
    dependencies=[*_G_CORE, Depends(require_any_permission(Permission.ATTENDANCE_VIEW))],
)
app.include_router(
    v2_settings_router, prefix="/api", tags=["V2 Admin: Settings"], dependencies=_G_ADMIN
)
app.include_router(
    institution_settings_router, tags=["Institution settings"], dependencies=_G_ADMIN
)
app.include_router(
    v2_students_router, prefix="/api", tags=["V2 Admin: Students"], dependencies=_G_ADMIN
)
app.include_router(
    v2_subjects_router, prefix="/api", tags=["V2 Admin: Subjects"], dependencies=_G_ADMIN
)
app.include_router(
    v2_timetable_router,
    prefix="/api",
    tags=["V2 Admin: Timetable"],
    dependencies=[*_G_ADMIN, *_G_TIMETABLE_CAPABILITY],
)
app.include_router(
    v2_timetable_versions_router,
    prefix="/api",
    tags=["V2 Admin: Timetable Versions"],
    dependencies=[*_G_ADMIN, *_G_TIMETABLE_CAPABILITY],
)
app.include_router(
    me_timetable_router,
    tags=["Me: Timetable"],
    dependencies=_G_CORE,
)
app.include_router(
    v2_admin_leaves_router, prefix="/api", tags=["V2 Admin: Leaves"], dependencies=_G_LEAVES
)
from app.core.tenancy.break_glass import gated_no_impersonation as _gated_no_impersonation  # noqa: E402

# The generic workflow act route can mirror fee.refund and admission state
# changes, so it must carry the same no-impersonation guard as the dedicated
# fee/admission routers. Without it, a support session could mutate money via
# the alternate path.
app.include_router(
    workflow_api.router, dependencies=[*_G_LIFECYCLE, Depends(_gated_no_impersonation())]
)
app.include_router(
    admissions_router, dependencies=[*_G_ADMISSIONS, Depends(_gated_no_impersonation())]
)
# Public admissions portal: intentionally NO auth/module gates (unauthenticated
# by design, rate-limited in the handlers, tenant resolved by slug).
app.include_router(admissions_public_router)
app.include_router(
    employees_router, dependencies=[Depends(_gated_route(_Module.EMPLOYEES))]
)
app.include_router(fees_router, dependencies=[*_G_FEES, Depends(_gated_no_impersonation())])
app.include_router(exit_router, dependencies=_G_LIFECYCLE)
app.include_router(exams_router, dependencies=_G_EXAMS)
app.include_router(exam_management_templates_router, dependencies=_G_EXAM_MANAGEMENT)
app.include_router(exam_management_examinations_router, dependencies=_G_EXAM_MANAGEMENT)
app.include_router(exam_management_papers_router, dependencies=_G_EXAM_MANAGEMENT)
app.include_router(exam_management_setup_router, dependencies=_G_EXAM_MANAGEMENT)
app.include_router(progression_router, dependencies=_G_LIFECYCLE)
app.include_router(reporting_router, dependencies=_G_ADMIN)
app.include_router(discipline_router, dependencies=_G_ADMIN)
app.include_router(academics_router, dependencies=_G_ADMIN)
app.include_router(messaging_router, dependencies=_G_NOTIFY)
app.include_router(withdrawal_router, dependencies=_G_ADMIN)
app.include_router(integrations_router, dependencies=_G_ADMIN)
app.include_router(public_api_router)
app.include_router(workflow_api.documents_router, dependencies=_G_LIFECYCLE)
app.include_router(
    v2_smartboards_router, prefix="/api", tags=["V2 Admin: SmartBoards"], dependencies=_G_BOARD
)
app.include_router(
    v2_media_push_router,
    prefix="/api",
    tags=["V2 Admin: Media Push"],
    dependencies=[Depends(_gated_route(_Module.MEDIA_PUSH))],
)
app.include_router(
    v2_sections_router, prefix="/api", tags=["V2 Admin: Sections"], dependencies=_G_ADMIN
)
app.include_router(
    v2_departments_router, prefix="/api", tags=["V2 Admin: Departments"], dependencies=_G_ADMIN
)
app.include_router(
    campuses_router, dependencies=_G_ADMIN
)
app.include_router(
    v2_syllabus_router, prefix="/api", tags=["Syllabus & Curriculum"], dependencies=_G_SYLLABUS
)
app.include_router(
    v2_allocation_router, prefix="/api", tags=["V2 Admin: Allocations"], dependencies=_G_ADMIN
)

# Platform (super-admin ops) — /api/v1/platform/* (class: PLATFORM, audited)
app.include_router(org_router, tags=["Organization Overview"])
app.include_router(platform_router, tags=["Platform"])
app.include_router(support_router, tags=["Support Sessions"])
# ID Card platform governance: no tenant module gate, no tenant data access.
app.include_router(idcard_platform_router)
app.include_router(idcard_access_platform_router)

# Me (tenant projections) — /api/v1/me/* (class: TENANT)
app.include_router(me_router, tags=["Me"])

app.include_router(v2_reports_router, tags=["Faculty: Reports"], dependencies=_G_CORE)
app.include_router(
    v2_user_notifications_router,
    prefix="/api",
    tags=["V2 Admin: User Notifications"],
    dependencies=_G_NOTIFY,
)

app.include_router(admin_reports_router, tags=["Admin: Reports"], dependencies=_G_ADMIN)
app.include_router(holidays_router, tags=["Admin: Holidays"], dependencies=_G_ADMIN)
app.include_router(
    calendar_day_tasks_router, tags=["Admin: Calendar Day Tasks"], dependencies=_G_ADMIN_CALENDAR
)
app.include_router(
    calendar_sources_router, tags=["Admin: Calendar Sources"], dependencies=_G_ADMIN_CALENDAR
)
app.include_router(
    authority_documents_router, tags=["Admin: Authority Documents"], dependencies=_G_ADMIN
)
app.include_router(
    exam_series_router, tags=["Admin: Exam Series"], dependencies=_G_ADMIN
)
app.include_router(
    exam_sessions_router, tags=["Admin: Exam Sessions"], dependencies=_G_ADMIN
)
app.include_router(
    calendar_actions_router, tags=["Admin: Calendar Actions"], dependencies=_G_ADMIN
)

# Artifact engine — module gating is per-kind inside ArtifactService, not here.
app.include_router(artifacts_router, tags=["Artifacts"])

# V1 Faculty Resources Router
app.include_router(resource_router, tags=["Faculty: Resources"], dependencies=_G_RESOURCES)

# V1 Admin Board Config Router
app.include_router(
    admin_config.router, prefix="/api/v1/admin", tags=["Admin: Board Config"], dependencies=_G_BOARD
)
app.include_router(public_branding.router, prefix="/api/v1", tags=["Public: Promo Poster"])
app.include_router(public_branding.branding_router, prefix="/api/v1", tags=["Public: Institution Branding"])
app.include_router(whatsapp.router, prefix="/api/v1", tags=["WhatsApp"], dependencies=_G_NOTIFY)

# V1 Student Resources Router
app.include_router(student_resource_router, tags=["Student: Resources"], dependencies=_G_RESOURCES)

# Transport (bus attendance) — /api/v1/transport/* (M1 MVP)
app.include_router(
    transport.router, prefix="/api/v1/transport", tags=["Transport: Bus"],
    dependencies=_G_TRANSPORT + _G_BUS_APP,
)
app.include_router(
    transport.admin_router,
    dependencies=_G_CORE + _G_TRANSPORT,
)


# ── Slot Definitions (Time blueprint) ─────────────────────────────────────────


async def _resolve_institution_from_ctx(user_id: str) -> str:
    """Resolve institution_id from user's DB primary key."""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.user import User

    factory = get_session_factory()
    async with factory() as session:
        stmt = select(User.institution_id).where(User.id == user_id)
        result = await session.execute(stmt)
        inst = result.scalar_one_or_none()
        if not inst:
            # No default tenant. A row with no institution belongs to
            # no school, and guessing one would leak data across tenants.
            raise HTTPException(
                status_code=403,
                detail="User has no institution - refusing to guess a tenant.",
            )
        return inst


@app.get("/api/v1/admin/slot-definitions")
async def get_slot_definitions(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.SESSION_VIEW])),
):
    from app.services.academic.slot_definition_service import SlotDefinitionService

    institution_id = await _resolve_institution_from_ctx(ctx.user_id)
    defs = await SlotDefinitionService.get_definitions(institution_id)
    if not defs:
        return {"slots": [], "settings": {}}
    return defs


@app.put("/api/v1/admin/slot-definitions")
async def update_slot_definitions(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.SESSION_CREATE])),
):
    from app.services.academic.slot_definition_service import SlotDefinitionService

    institution_id = await _resolve_institution_from_ctx(ctx.user_id)
    new_slots = body.get("slots", [])

    # Validate slot structure
    for i, slot in enumerate(new_slots):
        if "period_number" not in slot:
            raise HTTPException(
                status_code=400, detail=f"Slot at index {i} missing required field 'period_number'"
            )
        if "start" not in slot or "end" not in slot:
            raise HTTPException(
                status_code=400,
                detail=f"Slot at index {i} missing required fields 'start' and/or 'end'",
            )
        # Validate time format
        try:
            sh, sm = map(int, slot["start"].split(":"))
            eh, em = map(int, slot["end"].split(":"))
            if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
                raise ValueError
        except (ValueError, AttributeError):
            raise HTTPException(
                status_code=400, detail=f"Slot at index {i} has invalid time format. Use HH:MM"
            )
        if slot.get("slot_type", "regular") not in ("regular", "lab", "break"):
            raise HTTPException(
                status_code=400,
                detail=f"Slot at index {i} has invalid slot_type; use regular, lab or break",
            )

    try:
        updated_ids = await SlotDefinitionService.save_definitions(institution_id, new_slots)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"message": "Slot definitions saved", "updated_slot_ids": updated_ids}


@app.post("/api/v1/admin/slot-definitions")
async def create_slot_definition(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.SESSION_CREATE])),
):
    from app.services.academic.slot_definition_service import SlotDefinitionService

    institution_id = await _resolve_institution_from_ctx(ctx.user_id)

    # Validate required fields
    required_fields = ["period_number", "period_name", "start", "end"]
    for field in required_fields:
        if field not in body:
            raise HTTPException(status_code=400, detail=f"Missing required field '{field}'")

    # Validate time format
    try:
        sh, sm = map(int, body["start"].split(":"))
        eh, em = map(int, body["end"].split(":"))
        if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
            raise ValueError
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid time format. Use HH:MM")
    if body.get("slot_type", "regular") not in ("regular", "lab", "break"):
        raise HTTPException(
            status_code=400, detail="Invalid slot_type; use regular, lab or break"
        )

    # Add to existing definitions
    existing = await SlotDefinitionService.get_definitions(institution_id)
    existing_slots = existing.get("slots", []) if existing else []

    # Check for duplicate period_number
    for slot in existing_slots:
        if slot.get("period_number") == body["period_number"]:
            raise HTTPException(
                status_code=409, detail=f"Period number {body['period_number']} already exists"
            )

    # Add new slot
    new_slot = {
        "period_number": body["period_number"],
        "period_name": body["period_name"],
        "start": body["start"],
        "end": body["end"],
        "is_break": body.get("is_break", False),
        "slot_type": body.get("slot_type", "break" if body.get("is_break") else "regular"),
        "sort_order": body.get("sort_order", body["period_number"]),
    }
    existing_slots.append(new_slot)

    # Sort by sort_order
    existing_slots.sort(key=lambda s: s.get("sort_order", 0))

    updated_ids = await SlotDefinitionService.save_definitions(institution_id, existing_slots)
    return {"message": "Slot definition created", "updated_slot_ids": updated_ids}


@app.delete("/api/v1/admin/slot-definitions/{period_number}")
async def delete_slot_definition(
    period_number: int,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.SESSION_CREATE])),
):
    from app.services.academic.slot_definition_service import SlotDefinitionService

    institution_id = await _resolve_institution_from_ctx(ctx.user_id)

    # Get existing definitions
    existing = await SlotDefinitionService.get_definitions(institution_id)
    if not existing:
        raise HTTPException(status_code=404, detail="No slot definitions found")

    existing_slots = existing.get("slots", [])

    # Find and remove the slot with the given period_number
    updated_slots = [s for s in existing_slots if s.get("period_number") != period_number]
    if len(updated_slots) == len(existing_slots):
        raise HTTPException(status_code=404, detail=f"Period number {period_number} not found")

    updated_ids = await SlotDefinitionService.save_definitions(institution_id, updated_slots)
    return {"message": "Slot definition deleted", "updated_slot_ids": updated_ids}


@app.get("/", tags=["Root"])
async def root():
    return {
        "message": "Welcome to IntelliAttend API v2.1 (Optimized)",
        "version": "2.1.0",
        **({"docs": "/docs"} if _DOCS_ENABLED else {}),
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

# --- QA gap-closure modules ---
from app.modules.access.router import router as access_router
from app.modules.accounts import subscribers as _accounts_subscribers
from app.modules.accounts.router import router as accounts_router
from app.modules.hostel.router import router as hostel_router
from app.modules.kitchen.router import router as kitchen_router
from app.modules.planning.router import router as planning_grids_router
from app.modules.stores.router import router as stores_router
from app.modules.student_expenses.router import (
    portal_users_router as student_expenses_portal_users_router,
)
from app.modules.student_expenses.router import router as student_expenses_router

_G_HOSTEL = [Depends(_gated_route(_Module.HOSTEL_SEATS))]
_G_KITCHEN = [Depends(_gated_route(_Module.KITCHEN_INVENTORY))]
_G_ACCOUNTS = [Depends(_gated_route(_Module.ACCOUNTS))]
_G_STORES = [Depends(_gated_route(_Module.STORES))]
_G_STUDENT_EXPENSES = [Depends(_gated_route(_Module.STUDENT_EXPENSES))]

app.include_router(hostel_router, tags=["Hostel: Seat Inventory"], dependencies=_G_HOSTEL)
app.include_router(kitchen_router, tags=["Hostel: Kitchen"], dependencies=_G_KITCHEN)
app.include_router(accounts_router, tags=["Accounts"], dependencies=_G_ACCOUNTS)
app.include_router(access_router, tags=["Contextual Access"], dependencies=_G_ADMIN)
app.include_router(planning_grids_router, tags=["Admin: Planning Grids"], dependencies=_G_ADMIN)
app.include_router(stores_router, tags=["Stores"], dependencies=_G_STORES)
app.include_router(student_expenses_router, tags=["Student Expenses"], dependencies=_G_STUDENT_EXPENSES)
app.include_router(
    student_expenses_portal_users_router,
    tags=["Student Expenses Portal Users"],
    dependencies=_G_STUDENT_EXPENSES,
)
