import logging
import contextvars
import uuid
from typing import Optional

# Context variable to store the trace ID for the current async task/request
request_trace_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "request_trace_id", default=None
)

class TraceIdFilter(logging.Filter):
    """
    Logging filter that injects the current request's trace ID into the log record.
    """
    def filter(self, record):
        record.trace_id = request_trace_id.get() or "no-trace"
        return True

def setup_logging():
    """
    Configure structured logging with Trace ID support.
    """
    # Use the existing logging config but add our filter
    root_logger = logging.getLogger()
    
    # Create a formatter that includes the trace_id
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - [%(trace_id)s] - %(levelname)s - %(message)s'
    )
    
    # Add the filter to all existing handlers
    trace_filter = TraceIdFilter()
    for handler in root_logger.handlers:
        handler.addFilter(trace_filter)
        handler.setFormatter(formatter)

def get_trace_id() -> str:
    """Retrieve the current request's trace ID or generate a new one if missing."""
    tid = request_trace_id.get()
    if not tid:
        tid = str(uuid.uuid4())
        request_trace_id.set(tid)
    return tid
