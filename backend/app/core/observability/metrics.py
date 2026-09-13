import logging
import time

import psutil
from fastapi import Request
from opentelemetry import metrics
from opentelemetry.metrics import CallbackOptions, Observation
from prometheus_client import Counter, Gauge
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)

_system_stats = {
    "cpu": 0.0,
    "mem_percent": 0.0,
    "mem_used": 0,
    "disk_percent": 0.0,
    "open_fds": 0,
    "ws_active": 0,
}


def get_meter(name: str):
    return metrics.get_meter(name)


meter = get_meter("intelliattend-core")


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


http_requests_total = meter.create_counter(
    name="http_requests_total", description="Total number of HTTP requests", unit="1"
)

http_request_duration_seconds = meter.create_histogram(
    name="http_request_duration_seconds", description="HTTP request latency in seconds", unit="s"
)

http_requests_in_progress = meter.create_up_down_counter(
    name="http_requests_in_progress",
    description="Number of HTTP requests currently being processed",
    unit="1",
)

trust_validation_duration = meter.create_histogram(
    name="trust_validation_duration", description="Time spent validating trust tokens", unit="ms"
)

trust_score_current = meter.create_up_down_counter(
    name="trust_score_current", description="Current trust score of incoming attendance marks"
)

api_exceptions_total = meter.create_counter(
    name="api_exceptions_total",
    description="Total number of exceptions caught by middleware",
    unit="1",
)

system_cpu_percent = meter.create_observable_gauge(
    name="system_cpu_percent",
    description="Current system CPU utilization percentage",
    unit="%",
    callbacks=[observe_cpu],
)

system_memory_percent = meter.create_observable_gauge(
    name="system_memory_percent",
    description="Current system memory utilization percentage",
    unit="%",
    callbacks=[observe_mem_percent],
)

system_memory_used_bytes = meter.create_observable_gauge(
    name="system_memory_used_bytes",
    description="Current system memory used in bytes",
    unit="By",
    callbacks=[observe_mem_used],
)

system_disk_percent = meter.create_observable_gauge(
    name="system_disk_percent",
    description="Current system disk utilization percentage",
    unit="%",
    callbacks=[observe_disk_percent],
)

system_open_fds = meter.create_observable_gauge(
    name="system_open_fds",
    description="Number of open file descriptors for the process",
    unit="1",
    callbacks=[observe_open_fds],
)

websocket_connections_active = meter.create_observable_gauge(
    name="websocket_connections_active",
    description="Number of active WebSocket connections",
    unit="1",
    callbacks=[observe_ws_active],
)

websocket_rooms_active = meter.create_observable_gauge(
    name="websocket_rooms_active",
    description="Number of active WebSocket rooms",
    unit="1",
    callbacks=[],
)

websocket_connections_by_type = meter.create_up_down_counter(
    name="websocket_connections_by_type",
    description="Active WebSocket connections per room type",
    unit="1",
)

websocket_messages_sent_total = meter.create_counter(
    name="websocket_messages_sent_total",
    description="Total number of WebSocket messages sent",
    unit="1",
)

websocket_broadcast_errors_total = meter.create_counter(
    name="websocket_broadcast_errors_total",
    description="Total number of WebSocket broadcast errors",
    unit="1",
)

websocket_connect_total = meter.create_counter(
    name="websocket_connect_total",
    description="Total number of WebSocket connections established",
    unit="1",
)

websocket_disconnect_total = meter.create_counter(
    name="websocket_disconnect_total",
    description="Total number of WebSocket disconnections",
    unit="1",
)

requests_by_role_total = meter.create_counter(
    name="requests_by_role_total",
    description="Total number of requests per authenticated role",
    unit="1",
)


# Prometheus client gauges (appear on /metrics endpoint)
_prom_ws_connections = Gauge("ws_connections_active", "Active WebSocket connections")
_prom_ws_rooms = Gauge("ws_rooms_active", "Active WebSocket rooms")
_prom_ws_messages = Counter("ws_messages_sent_total", "Total WS messages sent", ["type"])
_prom_ws_errors = Counter("ws_broadcast_errors_total", "Total WS broadcast errors", ["type"])
_prom_ws_connects = Counter("ws_connects_total", "Total WS connections", ["type"])
_prom_ws_disconnects = Counter("ws_disconnects_total", "Total WS disconnections", ["type"])


def update_system_stats():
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


def set_active_websockets(count: int, rooms: int = 0):
    _system_stats["ws_active"] = count
    _prom_ws_connections.set(count)
    _prom_ws_rooms.set(rooms)


def record_ws_connect(room_type: str = "unknown"):
    websocket_connect_total.add(1, {"type": room_type})
    websocket_connections_by_type.add(1, {"type": room_type})
    _prom_ws_connects.labels(type=room_type).inc()


def record_ws_disconnect(room_type: str = "unknown"):
    websocket_disconnect_total.add(1, {"type": room_type})
    websocket_connections_by_type.add(-1, {"type": room_type})
    _prom_ws_disconnects.labels(type=room_type).inc()


def record_ws_message(room_type: str = "unknown"):
    websocket_messages_sent_total.add(1, {"type": room_type})
    _prom_ws_messages.labels(type=room_type).inc()


def record_ws_error(room_type: str = "unknown"):
    websocket_broadcast_errors_total.add(1, {"type": room_type})
    _prom_ws_errors.labels(type=room_type).inc()


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        http_requests_in_progress.add(1)

        start_time = time.time()
        method = request.method
        route = self._get_route_template(request)
        status_code = 500

        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception as e:
            api_exceptions_total.add(1, {"type": type(e).__name__})
            raise e
        finally:
            duration = time.time() - start_time
            http_requests_in_progress.add(-1)

            labels = {"method": method, "route": route, "status_code": str(status_code)}
            http_request_duration_seconds.record(duration, labels)
            http_requests_total.add(1, labels)

            role = self._extract_role(request)
            requests_by_role_total.add(1, {"role": role or "anonymous"})

    def _get_route_template(self, request: Request) -> str:
        path = request.url.path
        if path.startswith("/api/v1/attendance/"):
            return "/api/v1/attendance/{id}"
        if path.startswith("/api/v1/student/"):
            return "/api/v1/student/{id}"
        if path.startswith("/api/v1/session/"):
            return "/api/v1/session/{id}"
        if path.startswith("/api/v1/health/"):
            return "/api/v1/health"
        if path.startswith("/api/v1/infra/"):
            return "/api/v1/infra/{id}"
        return path

    def _extract_role(self, request: Request) -> str | None:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ")[1]
            try:
                import jwt

                from app.core.config import settings

                payload = jwt.decode(
                    token,
                    settings.JWT_SECRET,
                    algorithms=[settings.JWT_ALGORITHM],
                    options={"verify_exp": False},
                )
                role: str | None = payload.get("role")
                return role
            except Exception:
                return None
        return None
