import contextvars
import json
import logging
import os
import time
import uuid

from app.core.config import settings

request_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_trace_id", default=None
)


def logger_event(self, event_name: str, **kwargs):
    msg = f"EVENT: {event_name} | " + " ".join(f"{k}={v}" for k, v in kwargs.items())
    self.info(msg, extra={"extra_info": kwargs})


setattr(logging.Logger, "event", logger_event)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log_record = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", "no-trace"),
            "span_id": getattr(record, "span_id", "no-span"),
        }

        if hasattr(record, "extra_info"):
            log_record.update(record.extra_info)

        if record.exc_info:
            log_record["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_record)


class TraceIdFilter(logging.Filter):
    def filter(self, record):
        record.trace_id = request_trace_id.get() or getattr(record, "otelTraceID", "no-trace")
        record.span_id = getattr(record, "otelSpanID", "no-span")
        return True


def setup_logging():
    log_dir = "logs"
    log_file = None
    try:
        os.makedirs(log_dir, exist_ok=True)
        log_file = os.path.join(log_dir, "app.log")
    except (PermissionError, OSError) as e:
        print(f"Warning: Cannot create log directory '{log_dir}': {e}. Logging to stdout only.")

    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, settings.LOG_LEVEL, logging.INFO))

    while root_logger.handlers:
        root_logger.removeHandler(root_logger.handlers[0])

    formatter: logging.Formatter
    if settings.ENVIRONMENT == "production":
        formatter = JsonFormatter()
    else:
        formatter = logging.Formatter(
            "%(asctime)s - %(name)s - [%(trace_id)s] - %(levelname)s - %(message)s"
        )

    trace_filter = TraceIdFilter()

    console_handler = logging.StreamHandler()
    console_handler.addFilter(trace_filter)
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    if log_file:
        try:
            from logging.handlers import TimedRotatingFileHandler

            file_handler = TimedRotatingFileHandler(
                log_file,
                when="midnight",
                interval=1,
                backupCount=14,
                utc=True,
            )
            file_handler.addFilter(trace_filter)
            file_handler.setFormatter(formatter)
            root_logger.addHandler(file_handler)
        except (PermissionError, OSError) as e:
            print(f"Warning: Cannot write log file '{log_file}': {e}. Logging to stdout only.")

    logging.getLogger("apscheduler").setLevel(logging.WARNING)

    logging.info("Logging system initialized. Persistent log at: %s", log_file)


async def log_request_middleware(request, call_next):
    url = str(request.url)
    method = request.method
    _client_ip = request.client.host if request.client else "unknown"
    _user_agent = request.headers.get("user-agent", "unknown")

    trace_id = request.headers.get("X-Trace-ID", str(uuid.uuid4()))
    token = request_trace_id.set(trace_id)

    start_time = time.time()

    device_id_header = request.headers.get("x-device-id", "MISSING")
    user_id = getattr(request.state, "user_id", "anonymous")

    if "/health" not in url:
        logging.info(f"➡️ {method} {url} | User: {user_id} | Device: {device_id_header}")

    try:
        response = await call_next(request)
        process_time = (time.time() - start_time) * 1000

        if "/health" not in url:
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
    tid = request_trace_id.get()
    if not tid:
        tid = str(uuid.uuid4())
        request_trace_id.set(tid)
    return tid
