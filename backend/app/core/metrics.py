import logging
import psutil
import os
from opentelemetry import metrics
from opentelemetry.metrics import CallbackOptions, Observation

logger = logging.getLogger(__name__)

# Global state to hold the latest system metrics for the OTel callbacks
_system_stats = {
    "cpu": 0.0,
    "mem_percent": 0.0,
    "mem_used": 0,
    "disk_percent": 0.0,
    "open_fds": 0,
    "ws_active": 0
}

def get_meter(name: str):
    """Utility to get a meter for a specific module"""
    return metrics.get_meter(name)

# Define Core Application Meter
meter = get_meter("intelliattend-core")

# --- Callbacks for Gauges ---

def observe_cpu(options: CallbackOptions):
    yield Observation(_system_stats["cpu"])

def observe_mem_percent(options: CallbackOptions):
    yield Observation(_system_stats["mem_percent"])

def observe_mem_used(options: CallbackOptions):
    yield Observation(_system_stats["mem_used"])

def observe_disk_percent(options: CallbackOptions):
    yield Observation(_system_stats["disk_percent"])

def observe_open_fds(options: CallbackOptions):
    yield Observation(_system_stats["open_fds"])

def observe_ws_active(options: CallbackOptions):
    yield Observation(_system_stats["ws_active"])

# --- HTTP Metrics ---

http_requests_total = meter.create_counter(
    name="http_requests_total",
    description="Total number of HTTP requests",
    unit="1"
)

http_request_duration_seconds = meter.create_histogram(
    name="http_request_duration_seconds",
    description="HTTP request latency in seconds",
    unit="s"
)

http_requests_in_progress = meter.create_up_down_counter(
    name="http_requests_in_progress",
    description="Number of HTTP requests currently being processed",
    unit="1"
)

# --- Business Metrics ---

trust_validation_duration = meter.create_histogram(
    name="trust_validation_duration",
    description="Time spent validating trust tokens",
    unit="ms"
)

# Note: Using UpDownCounter for Trust Score as it's easier to set manually than a callback Gauge here
trust_score_current = meter.create_up_down_counter(
    name="trust_score_current",
    description="Current trust score of incoming attendance marks"
)

api_exceptions_total = meter.create_counter(
    name="api_exceptions_total",
    description="Total number of exceptions caught by middleware",
    unit="1"
)

# --- System Metrics (Observable Gauges) ---

system_cpu_percent = meter.create_observable_gauge(
    name="system_cpu_percent",
    description="Current system CPU utilization percentage",
    unit="%",
    callbacks=[observe_cpu]
)

system_memory_percent = meter.create_observable_gauge(
    name="system_memory_percent",
    description="Current system memory utilization percentage",
    unit="%",
    callbacks=[observe_mem_percent]
)

system_memory_used_bytes = meter.create_observable_gauge(
    name="system_memory_used_bytes",
    description="Current system memory used in bytes",
    unit="By",
    callbacks=[observe_mem_used]
)

system_disk_percent = meter.create_observable_gauge(
    name="system_disk_percent",
    description="Current system disk utilization percentage",
    unit="%",
    callbacks=[observe_disk_percent]
)

system_open_fds = meter.create_observable_gauge(
    name="system_open_fds",
    description="Number of open file descriptors for the process",
    unit="1",
    callbacks=[observe_open_fds]
)

# --- WebSocket Metrics ---

websocket_connections_active = meter.create_observable_gauge(
    name="websocket_connections_active",
    description="Number of active WebSocket connections",
    unit="1",
    callbacks=[observe_ws_active]
)

# --- User Metrics (Aggregated by Role for Cardinality) ---

requests_by_role_total = meter.create_counter(
    name="requests_by_role_total",
    description="Total number of requests per authenticated role",
    unit="1"
)

def update_system_stats():
    """Update the global cache with fresh metrics from psutil"""
    try:
        _system_stats["cpu"] = psutil.cpu_percent()
        mem = psutil.virtual_memory()
        _system_stats["mem_percent"] = mem.percent
        _system_stats["mem_used"] = mem.used
        disk = psutil.disk_usage("/")
        _system_stats["disk_percent"] = disk.percent
        proc = psutil.Process()
        _system_stats["open_fds"] = proc.num_fds()
    except Exception as e:
        logger.error(f"Error updating system stats: {e}")

def set_active_websockets(count: int):
    """Set the current active WebSocket count"""
    _system_stats["ws_active"] = count
