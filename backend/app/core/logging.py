import contextvars
import json
import logging
import os
import time
import uuid

from app.core.config import settings

# Context variable to store the trace ID for the current async task/request
request_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_trace_id", default=None
)


class JsonFormatter(logging.Formatter):
    """
    JSON log formatter for production environments.
    """

    def format(self, record: logging.LogRecord) -> str:
        log_record = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", "no-trace"),
            "span_id": getattr(record, "span_id", "no-span"),
        }

        # Add extra fields if present
        if hasattr(record, "extra_info"):
            log_record.update(record.extra_info)

        if record.exc_info:
            log_record["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_record)


class TraceIdFilter(logging.Filter):
    """
    Logging filter that injects the current request's trace ID into the log record.
    """

    def filter(self, record):
        # OpenTelemetry LoggingInstrumentor will also inject trace_id/span_id
        # if they are available in the current context.
        record.trace_id = request_trace_id.get() or getattr(record, "otelTraceID", "no-trace")
        record.span_id = getattr(record, "otelSpanID", "no-span")
        return True


def setup_logging():
    """
    Configure structured logging with Trace ID support and persistent file output.
    """
    log_dir = "logs"
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)

    log_file = os.path.join(log_dir, "app.log")

    # Root logger configuration
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, settings.LOG_LEVEL, logging.INFO))

    # Clear existing handlers
    while root_logger.handlers:
        root_logger.removeHandler(root_logger.handlers[0])

    # Select Formatter based on environment
    if settings.ENVIRONMENT == "production":
        formatter = JsonFormatter()
    else:
        formatter = logging.Formatter(
            "%(asctime)s - %(name)s - [%(trace_id)s] - %(levelname)s - %(message)s"
        )

    trace_filter = TraceIdFilter()

    # 1. Console Handler
    console_handler = logging.StreamHandler()
    console_handler.addFilter(trace_filter)
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    # 2. File Handler (Persistent)
    file_handler = logging.FileHandler(log_file)
    file_handler.addFilter(trace_filter)
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)

    for noisy in ("apscheduler", "google.api_core", "google.cloud", "grpc", "urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.info("Logging system initialized. Persistent log at: %s", log_file)


CATEGORY_MAP: list[tuple[str, str]] = [
    ("/api/v1/health", "HEALTH"),
    ("/api/v1/websocket", "WS"),
    ("/api/v1/attendance", "ATTEND"),
    ("/api/v2/attendance", "ATTEND"),
    ("/api/v1/auth", "AUTH"),
    ("/api/v1/session", "SESSION"),
    ("/api/v1/student", "STUDENT"),
    ("/api/v1/faculty", "FACULTY"),
    ("/api/v1/admin", "ADMIN"),
    ("/api/v1/super-admin", "SUPER"),
    ("/api/v1/board", "BOARD"),
    ("/api/v1/schedule", "SCHED"),
    ("/api/v1/device", "DEVICE"),
    ("/api/v1/sync", "SYNC"),
    ("/api/v1/analytics", "ANALYTICS"),
    ("/api/v1/infra", "INFRA"),
    ("/api/v1/time", "TIME"),
    ("/metrics", "METRICS"),
    ("/docs", "DOCS"),
    ("/openapi.json", "OPENAPI"),
]


def _categorize(path: str) -> str:
    for prefix, tag in CATEGORY_MAP:
        if path.startswith(prefix):
            return tag
    return "OTHER"


async def log_request_middleware(request, call_next):
    path = request.url.path
    method = request.method
    category = _categorize(path)

    trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4()))
    token = request_trace_id.set(trace_id)

    start_time = time.time()

    try:
        response = await call_next(request)
        ms = (time.time() - start_time) * 1000

        if ms < 100:
            dur = f"{ms:.1f}ms"
        elif ms < 1000:
            dur = f"{ms:.0f}ms"
        else:
            dur = f"{ms/1000:.1f}s"

        status = response.status_code
        icon = "✓" if status < 400 else "✗" if status < 500 else "💥"
        logging.info(f"[{category:>8}] {method:<6} {path:<50} {icon} {status}  {dur}")
        return response
    finally:
        request_trace_id.reset(token)


def get_trace_id() -> str:
    """Retrieve the current request's trace ID or generate a new one if missing."""
    tid = request_trace_id.get()
    if not tid:
        tid = str(uuid.uuid4())
        request_trace_id.set(tid)
    return tid
