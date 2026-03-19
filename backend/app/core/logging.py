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
    Configure structured logging with Trace ID support and persistent file output.
    """
    import os
    log_dir = "logs"
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)
        
    log_file = os.path.join(log_dir, "app.log")
    
    # Root logger configuration
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    
    # Create a formatter that includes the trace_id
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - [%(trace_id)s] - %(levelname)s - %(message)s'
    )
    
    # Add the filter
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
    
    logging.info("Logging system initialized. Persistent log at: %s", log_file)

async def log_request_middleware(request, call_next):
    """Middleware to log every incoming request for deep debugging."""
    import time
    from fastapi import Request
    
    url = str(request.url)
    method = request.method
    trace_id = get_trace_id()
    
    # Try to get body without consuming it
    body = b""
    if method == "POST":
        try:
            body = await request.body()
            # Restore stream for the route handler
            async def receive():
                return {"type": "http.request", "body": body}
            request._receive = receive
        except Exception:
            body = b"<error reading body>"

    logging.info(f"➡️ Incoming {method} {url} | Body: {body.decode()[:500]}")
    
    start_time = time.time()
    response = await call_next(request)
    process_time = (time.time() - start_time) * 1000
    
    logging.info(f"⬅️ Outgoing {response.status_code} | Process Time: {process_time:.2f}ms")
    return response

def get_trace_id() -> str:
    """Retrieve the current request's trace ID or generate a new one if missing."""
    tid = request_trace_id.get()
    if not tid:
        tid = str(uuid.uuid4())
        request_trace_id.set(tid)
    return tid
