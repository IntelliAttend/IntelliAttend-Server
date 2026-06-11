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

def logger_event(self, event_name: str, **kwargs):
    msg = f"EVENT: {event_name} | " + " ".join(f"{k}={v}" for k, v in kwargs.items())
    self.info(msg, extra={"extra_info": kwargs})

logging.Logger.event = logger_event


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

    # 3. Silence apscheduler log spam (Interval Heartbeat)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)

    logging.info("Logging system initialized. Persistent log at: %s", log_file)


async def log_request_middleware(request, call_next):
    """Middleware to log every incoming request for deep debugging."""
    url = str(request.url)
    method = request.method
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    # Trace ID setup for the request lifecycle
    trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4()))
    token = request_trace_id.set(trace_id)

    start_time = time.time()

    # Try to extract user ID and role if already set by previous middleware
    user_id = getattr(request.state, "user_id", "anonymous")

    auth_header = request.headers.get("authorization", "MISSING")
    device_id_header = request.headers.get("x-device-id", "MISSING")

    logging.info(f"➡️ {method} {url} | User: {user_id} | Device: {device_id_header}")

    try:
        response = await call_next(request)
        process_time = (time.time() - start_time) * 1000

        logging.info(
            f"⬅️ {response.status_code} | {process_time:.2f}ms",
            extra={
                "extra_info": {"status_code": response.status_code, "duration_ms": process_time}
            },
        )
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
